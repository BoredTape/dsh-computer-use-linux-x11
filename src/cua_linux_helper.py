#!/usr/bin/env python3
"""Native Linux CUA helper speaking the DSH JSONL protocol over stdio."""

from __future__ import annotations

import atexit
import base64
import hashlib
import io
import json
import os
import re
import shutil
import signal
import struct
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any

DISPLAY = os.environ.get("DISPLAY", ":0")
CAPABILITIES_METHODS = [
    "getCapabilities", "listApps", "findApps", "getApp", "launchApp", "activate", "show", "listWindows", "getState",
    "listActions", "getActionSchema", "performAction", "invoke", "mouseMove", "toggleMouse", "click", "setValue",
    "selectText", "typeText", "paste", "pressKey", "sendKeyEvent", "scroll", "drag", "screenshot",
]
CAPABILITIES = {
    "platform": "linux", "permissions": {"accessibility": True, "screenRecording": True},
    "appLevelAccessibility": True, "systemInput": True, "keyboard": ["window"], "browser": False,
    "coordinateSpace": "screenshot-pixels", "sessionLocked": False, "methods": CAPABILITIES_METHODS,
}
WINDOW_CACHE_SECONDS = 20.0
SNAPSHOT_SECONDS = 120.0
MODIFIER_KEYS = {"ctrl": "Control_L", "control": "Control_L", "alt": "Alt_L", "option": "Alt_L",
                 "shift": "Shift_L", "win": "Super_L", "command": "Super_L", "fn": "No_Symbol", "meta": "Super_L"}
SPECIAL_KEYS = {
    "enter": "Return", "return": "Return", "tab": "Tab", "space": "space", "escape": "Escape", "esc": "Escape",
    "backspace": "BackSpace", "delete": "Delete", "home": "Home", "end": "End", "pageup": "Prior", "pagedown": "Next",
    "up": "Up", "down": "Down", "left": "Left", "right": "Right", "capslock": "Caps_Lock", "numlock": "Num_Lock",
    "f1": "F1", "f2": "F2", "f3": "F3", "f4": "F4", "f5": "F5", "f6": "F6", "f7": "F7", "f8": "F8", "f9": "F9",
    "f10": "F10", "f11": "F11", "f12": "F12", "f13": "F13", "f14": "F14", "f15": "F15", "f16": "F16",
}
BUTTONS = {"left": 1, "middle": 2, "right": 3}
DSH_CURSOR_RGB = (30, 144, 255)
DSH_CURSOR_SIZE = 24
DSH_CURSOR_IDLE_SECONDS = 30.0


class NativeFailure(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class Window:
    id: str
    xid: int
    app: str
    title: str
    x: int
    y: int
    width: int
    height: int
    pid: int
    active: bool
    icon_name: str = ""

    def bounds(self) -> dict[str, int]:
        return {"x": self.x, "y": self.y, "width": self.width, "height": self.height}

    def describe(self) -> dict[str, Any]:
        return {"windowId": self.id, "appName": self.app, "title": self.title, "bounds": self.bounds(),
                "isOnScreen": True, "onCurrentSpace": True}


@dataclass
class Element:
    id: str
    role: str
    name: str
    x: int
    y: int
    width: int
    height: int
    states: set[str] = field(default_factory=set)
    actions: list[str] = field(default_factory=list)
    object: Any = None

    def bounds(self) -> dict[str, int]:
        return {"x": self.x, "y": self.y, "width": self.width, "height": self.height}


@dataclass
class Snapshot:
    id: str
    window_id: str | None
    app_handle: str
    text: str
    elements: dict[str, Element]


class LinuxDesktop:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._d = None
        self._windows: list[Window] = []
        self._windows_at = 0.0
        self._snapshots: dict[str, Snapshot] = {}
        self._last_snapshot_id = ""
        self._held_keys: set[str] = set()
        self._held_buttons: set[int] = set()
        self._pointer_visible: bool | None = None
        self._apps: dict[str, dict[str, Any]] = {}
        self._dsh_cursor: Any | None = None
        self._dsh_cursor_position: tuple[int, int] | None = None
        self._dsh_cursor_target: tuple[int, int] | None = None
        self._dsh_cursor_visible = False
        self._dsh_cursor_gc: Any | None = None
        self._dsh_cursor_image: Any | None = None
        self._dsh_cursor_shown_at = 0.0

    @property
    def d(self):
        if self._d is None:
            from Xlib import display
            self._d = display.Display(DISPLAY)
            self._d.set_access_control(False)
        return self._d

    def _wmctrl(self, *args: str) -> str:
        env = os.environ.copy()
        if not env.get("DISPLAY"):
            env["DISPLAY"] = DISPLAY
        try:
            result = subprocess.run(["wmctrl", *args], env=env, capture_output=True, text=True, timeout=5)
        except (FileNotFoundError, subprocess.SubprocessError):
            return ""
        if result.returncode != 0:
            return ""
        return result.stdout

    def windows(self, refresh: bool = False) -> list[Window]:
        with self._lock:
            if refresh or not self._windows or time.monotonic() - self._windows_at > WINDOW_CACHE_SECONDS:
                rows: list[Window] = []
                for line in self._wmctrl("-lpG").splitlines():
                    parts = line.split(None, 7)
                    if len(parts) < 6:
                        continue
                    try:
                        xid = int(parts[0], 16)
                        pid = int(parts[2])
                        if len(parts) < 7:
                            continue
                        x, y, width, height = (int(v) for v in parts[3:7])
                    except ValueError:
                        continue
                    title = parts[5] if len(parts) > 5 else ""
                    app = self._app_name(xid, pid)
                    rows.append(Window(f"w{xid:x}", xid, app, title, x, y, width, height, pid,
                                       xid == self.active_xid(), self._icon_name(xid)))
                self._windows = rows
                self._windows_at = time.monotonic()
            return list(self._windows)

    def active_xid(self) -> int:
        try:
            atom = self.d.intern_atom("_NET_ACTIVE_WINDOW")
            root = self.d.screen().root
            prop = root.get_full_property(atom, 32)
            return int(prop.value[0]) if prop and prop.value else 0
        except Exception:
            return 0

    def _prop_string(self, xid: int, atom_name: str) -> str:
        try:
            window = self.d.create_resource_object("window", xid)
            prop = window.get_full_property(self.d.intern_atom(atom_name), 0)
            if not prop:
                return ""
            if isinstance(prop.value, bytes):
                return prop.value.decode("utf-8", "replace").rstrip("\x00")
            return ""
        except Exception:
            return ""

    def _icon_name(self, xid: int) -> str:
        try:
            window = self.d.create_resource_object("window", xid)
            prop = window.get_full_property(self.d.intern_atom("WM_CLASS"), 8)
            if not prop:
                return ""
            parts = [p.decode("utf-8", "replace") for p in prop.value if isinstance(p, bytes)]
            return parts[-1] if parts else ""
        except Exception:
            return ""

    def _app_name(self, xid: int, pid: int) -> str:
        icon = self._icon_name(xid)
        if icon:
            return icon
        try:
            with open(f"/proc/{pid}/comm", encoding="utf-8", errors="replace") as handle:
                return handle.read().strip() or f"pid-{pid}"
        except OSError:
            return f"pid-{pid}"

    def find_window(self, window_id: str) -> Window:
        for window in self.windows():
            if window.id == window_id:
                return window
        raise NativeFailure("WINDOW_NOT_FOUND", f"Unknown windowId {window_id}")

    def app_handle(self, app: str, pid: int = 0) -> str:
        return "app:" + hashlib.sha256(f"linux:{app}:{pid}".encode()).hexdigest()[:24]

    def auth_id(self, app: str, executable: str) -> str:
        return hashlib.sha256(f"linux:{app}:{executable}".encode()).hexdigest()

    def applications(self, limit: int, query: str | None = None) -> list[dict[str, Any]]:
        seen: dict[str, dict[str, Any]] = {}
        for window in self.windows(refresh=True):
            key = f"{window.app}:{window.pid}"
            if key not in seen:
                seen[key] = {"isRunning": True, "pid": window.pid, "identity": window.app,
                             "name": window.app, "bundleId": self._executable(window.pid),
                             "id": self.app_handle(window.app, window.pid)}
            seen[key]["title"] = window.title
        rows = list(seen.values())
        desktop_handle = self.app_handle("VCLASS 桌面", os.getpid())
        desktop_windows = [w for w in self.windows() if w.app == "VCLASS 桌面"]
        rows.append({"isRunning": True, "pid": os.getpid(), "identity": "VCLASS 桌面", "name": "VCLASS 桌面",
                     "bundleId": desktop_handle, "id": desktop_handle,
                     "title": desktop_windows[0].title if desktop_windows else "VCLASS 桌面"})
        if query:
            needle = query.lower()
            rows = [row for row in rows if needle in f"{row['name']} {row.get('title','')}".lower()]
        rows = rows[:limit]
        for row in rows:
            self._apps[row["id"]] = row
        return rows

    def _executable(self, pid: int) -> str:
        try:
            return os.path.realpath(f"/proc/{pid}/exe")
        except OSError:
            return ""

    def resolve_app(self, selector: str) -> dict[str, Any]:
        for app in self.applications(500):
            if selector in (app["id"], app["name"], app["bundleId"]):
                return app
        if selector.startswith("app:"):
            raise NativeFailure("APP_NOT_FOUND", f"Unknown app selector {selector}")
        for name in (selector, shutil.which(selector) or ""):
            if name and os.path.exists(name):
                return {"isRunning": False, "identity": name, "name": os.path.basename(name),
                        "bundleId": name, "id": self.app_handle(os.path.basename(name), 0)}
        for window in self.windows(refresh=True):
            if window.app.lower() == selector.lower() or selector.lower() in window.title.lower():
                return self.resolve_app(self.app_handle(window.app, window.pid))
        raise NativeFailure("APP_NOT_FOUND", f"Cannot resolve app selector {selector}")

    def app_windows(self, app_handle: str) -> list[Window]:
        matching = [w for w in self.windows(refresh=True) if self.app_handle(w.app, w.pid) == app_handle]
        if not matching:
            app = self._apps.get(app_handle, {})
            name = app.get("name")
            if name:
                matching = [w for w in self.windows() if w.app == name]
        return matching

    # ---- screenshots -------------------------------------------------
    def screenshot(self, window: Window) -> dict[str, Any]:
        try:
            from PIL import ImageGrab
            image = ImageGrab.grab(xdisplay=DISPLAY, bbox=(window.x, window.y, window.x + window.width, window.y + window.height))
        except Exception as exc:
            raise NativeFailure("SCREENSHOT_FAILED", f"X11 screenshot failed: {exc}") from exc
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return {"mimeType": "image/png", "data": base64.b64encode(buffer.getvalue()).decode("ascii"),
                "pixelWidth": image.width, "pixelHeight": image.height, "windowId": window.id,
                "bounds": window.bounds(), "coordinateSpace": "window-pixels"}

    # ---- accessibility ----------------------------------------------
    def a11y_apps(self) -> Any:
        try:
            import pyatspi
            return pyatspi.Registry.getDesktop(0)
        except Exception as exc:
            raise NativeFailure("ACCESSIBILITY_UNAVAILABLE", f"AT-SPI unavailable: {exc}") from exc

    def _accessibility_object(self, app_handle: str, window: Window | None):
        for app in self.a11y_apps():
            try:
                if window and (app.name == window.app or self._icon_name(window.xid) == app.name):
                    return app
                if window and self._executable(window.pid) and app.name and app.name.lower() in self._executable(window.pid).lower():
                    return app
            except Exception:
                continue
        return None

    def _extents(self, obj: Any) -> tuple[int, int, int, int]:
        try:
            comp = obj.queryComponent()
            ext = comp.getExtents(pyatspi_coord_type(0))
            return int(ext.x), int(ext.y), int(ext.width), int(ext.height)
        except Exception:
            return 0, 0, 0, 0

    def accessibility_tree(self, app_handle: str, window: Window | None, max_elements: int, max_depth: int,
                          include_menus: bool) -> tuple[str, dict[str, Element]]:
        root = self._accessibility_object(app_handle, window)
        if root is None:
            lines = [f"window {window.id if window else app_handle}: AT-SPI application not exposed; use screenshot coordinates"]
            return "\n".join(lines), {}
        elements: dict[str, Element] = {}
        lines: list[str] = []
        visited = 0
        counter = [0]

        def walk(obj: Any, depth: int, prefix: str) -> None:
            nonlocal visited
            if visited >= max_elements or depth > max_depth:
                return
            try:
                role = obj.getRoleName() or "unknown"
                name = obj.name or ""
                x, y, width, height = self._extents(obj)
            except Exception:
                return
            visited += 1
            counter[0] += 1
            eid = f"e{len(elements) + 1}"
            if role == "menu" and not include_menus and depth > 0:
                return
            states = set()
            try:
                state_set = obj.getState()
                for state in pyatspi_state_names(state_set):
                    states.add(state)
            except Exception:
                pass
            actions: list[str] = []
            try:
                action = obj.queryAction()
                actions = [action.getName(index) for index in range(action.nActions)]
            except Exception:
                pass
            element = Element(eid, role, name, x, y, width, height, states, actions, obj)
            elements[eid] = element
            flags = " ".join(sorted(states))
            lines.append(f"{prefix}[{eid}] {role} {name!r} bounds=({x},{y},{width},{height}) states={flags} actions={actions}")
            try:
                for child in list(obj):
                    if visited < max_elements:
                        walk(child, depth + 1, prefix + "  ")
            except Exception:
                pass

        walk(root, 0, "")
        return "\n".join(lines), elements

    def state(self, app_handle: str, window_id: str | None, max_elements: int, max_depth: int,
              include_menus: bool) -> dict[str, Any]:
        targeted = [self.find_window(window_id)] if window_id else self.app_windows(app_handle)
        if not targeted:
            raise NativeFailure("NO_WINDOWS", "Selected application has no visible window")
        primary = targeted[0]
        tree, elements = self.accessibility_tree(app_handle, primary, max_elements, max_depth, include_menus)
        snapshot_id = "s" + hashlib.sha256(f"{time.time_ns()}{app_handle}{window_id}".encode()).hexdigest()[:24]
        snapshot = Snapshot(snapshot_id, window_id, app_handle, tree, elements)
        with self._lock:
            self._snapshots[snapshot_id] = snapshot
            self._last_snapshot_id = snapshot_id
            if len(self._snapshots) > 50:
                for old in list(self._snapshots)[:-50]:
                    self._snapshots.pop(old, None)
        return {"appHandle": app_handle, "windowId": window_id, "focusedWindowId": self._focused_id(),
                "snapshotId": snapshot_id, "tree": tree, "windows": [w.describe() for w in targeted],
                "truncated": False, "hasUnreadableElements": False}

    def _focused_id(self) -> str | None:
        xid = self.active_xid()
        return f"w{xid:x}" if xid else None

    def snapshot(self, params: dict[str, Any]) -> Snapshot:
        sid = params.get("snapshotId") or self._last_snapshot_id
        with self._lock:
            snapshot = self._snapshots.get(sid) if sid else None
        if snapshot is None:
            raise NativeFailure("STALE_SNAPSHOT", "Snapshot expired; read state again")
        return snapshot

    def element(self, params: dict[str, Any]) -> Element:
        snapshot = self.snapshot(params)
        element = snapshot.elements.get(params["elementId"])
        if element is None:
            raise NativeFailure("ELEMENT_NOT_FOUND", "Element is not in the selected snapshot")
        return element

    # ---- input -------------------------------------------------------
    def _sync(self) -> None:
        self.d.sync()

    def _keycode(self, key: str) -> int:
        from Xlib import XK
        normalized = key.lower()
        named = SPECIAL_KEYS.get(normalized, MODIFIER_KEYS.get(normalized, key))
        if len(named) == 1 and named.isalpha():
            named = f"a{named}" if named.islower() or normalized != key else named.upper()
        code = XK.string_to_keysym(named)
        if code == 0:
            code = XK.string_to_keysym(key)
        if code == 0:
            raise NativeFailure("INVALID_ARGUMENT", f"Unknown key {key}")
        result = self.d.keysym_to_keycode(code)
        if result == 0:
            raise NativeFailure("INVALID_ARGUMENT", f"Key {key} has no keycode on this layout")
        return result

    def _modifier_codes(self, modifiers: list[str]) -> list[int]:
        codes = []
        for modifier in modifiers or []:
            name = MODIFIER_KEYS.get(modifier.lower())
            if name:
                codes.append(self._keycode(name))
        return codes

    def _fake_key(self, code: int, down: bool) -> None:
        from Xlib.ext import xtest
        xtest.fake_input(self.d, 2 if down else 3, code & 0xff)  # KeyPress / KeyRelease
        self.d.sync()

    def _fake_button(self, button: int, down: bool) -> None:
        from Xlib.ext import xtest
        xtest.fake_input(self.d, 4 if down else 5, button & 0xff)  # ButtonPress / ButtonRelease
        self.d.sync()

    @staticmethod
    def _dsh_cursor_pixels() -> Any:
        from PIL import Image, ImageDraw

        scale = 2
        size = DSH_CURSOR_SIZE * scale
        image = Image.new("RGB", (size, size), (0, 0, 0))
        mask = Image.new("1", (size, size), 0)
        draw = ImageDraw.Draw(image)
        mask_draw = ImageDraw.Draw(mask)
        outline = (255, 255, 255)
        points = [(4 * scale, 2 * scale), (4 * scale, 19 * scale), (8 * scale, 15 * scale),
                  (11 * scale, 21 * scale), (14 * scale, 20 * scale), (11 * scale, 14 * scale),
                  (17 * scale, 14 * scale)]
        draw.polygon(points, fill=DSH_CURSOR_RGB, outline=outline)
        draw.line(points + [points[0]], fill=outline, width=scale, joint="curve")
        mask_draw.polygon(points, fill=1)
        mask_draw.line(points + [points[0]], fill=1, width=scale, joint="curve")
        return image, mask

    def _ensure_dsh_cursor(self):
        if self._dsh_cursor is not None:
            return self._dsh_cursor
        try:
            import Xlib.X
            from Xlib.ext import shape
            root = self.d.screen().root
            win = root.create_window(
                -DSH_CURSOR_SIZE, -DSH_CURSOR_SIZE, DSH_CURSOR_SIZE * 2, DSH_CURSOR_SIZE * 2, 0,
                self.d.screen().root_depth, Xlib.X.InputOutput, self.d.screen().root_visual,
                override_redirect=1, backing_store=Xlib.X.NotUseful,
            )
            win.shape_rectangles(shape.SO.Set, shape.SK.Input, 0, 0, 0, [])
            win.shape_rectangles(shape.SO.Set, shape.SK.Clip, 0, 0, 0, [])
            from Xlib import Xatom
            win.change_property(Xatom.WM_NAME, Xatom.STRING, 8, b"DSH_VIRTUAL_CURSOR")
            self._dsh_cursor_gc = win.create_gc()
            self._dsh_cursor_image, mask = self._dsh_cursor_pixels()
            mask_pixmap = root.create_pixmap(mask.width, mask.height, 1)
            mask_gc = mask_pixmap.create_gc()
            mask_pixmap.put_pil_image(mask_gc, 0, 0, mask)
            win.shape_mask(shape.SO.Set, shape.SK.Clip, 0, 0, mask_pixmap)
            self._dsh_cursor = win
        except Exception:
            self._dsh_cursor = None
        return self._dsh_cursor

    def _draw_dsh_cursor(self, x: int, y: int, visible: bool):
        win = self._ensure_dsh_cursor()
        if win is None:
            return
        try:
            if visible:
                root_geometry = self.d.screen().root.get_geometry()
                left = max(0, min(int(x) - DSH_CURSOR_SIZE // 2, root_geometry.width - DSH_CURSOR_SIZE * 2))
                top = max(0, min(int(y) - DSH_CURSOR_SIZE // 2, root_geometry.height - DSH_CURSOR_SIZE * 2))
                if self._dsh_cursor_gc and self._dsh_cursor_image:
                    win.put_pil_image(self._dsh_cursor_gc, 0, 0, self._dsh_cursor_image)
                win.configure(x=left, y=top, stack_mode=1)
                win.map()
                self.d.sync()
            else:
                win.unmap()
                self.d.sync()
        except Exception:
            pass

    def _set_dsh_cursor(self, x: int, y: int, visible: bool = True, move_pointer: bool = False):
        x, y = int(x), int(y)
        if move_pointer:
            try:
                self._pointer_origin = self.pointer()
                self._mouse_move(x, y)
            except Exception:
                self._pointer_origin = None
        self._dsh_cursor_target = (x, y)
        self._dsh_cursor_visible = visible
        self._dsh_cursor_shown_at = time.monotonic() if visible else 0.0
        self._draw_dsh_cursor(x, y, visible)

    def _restore_pointer(self) -> None:
        origin = getattr(self, "_pointer_origin", None)
        if origin is not None:
            try:
                self._mouse_move(*origin)
            except Exception:
                pass
            self._pointer_origin = None

    def cleanup(self) -> None:
        """Best-effort teardown of transient desktop state. Safe to call repeatedly."""
        self._dsh_cursor_target = None
        self._dsh_cursor_visible = False
        try:
            self._restore_pointer()
        except Exception:
            pass
        try:
            self._draw_dsh_cursor(0, 0, False)
        except Exception:
            pass
        win = self._dsh_cursor
        if win is not None:
            try:
                win.destroy()
                self.d.sync()
            except Exception:
                pass
            self._dsh_cursor = None
            self._dsh_cursor_gc = None
            self._dsh_cursor_image = None

    def _dsh_cursor_tick(self):
        while True:
            time.sleep(0.03)
            target = self._dsh_cursor_target
            if target is None or not self._dsh_cursor_visible:
                continue
            if time.monotonic() - self._dsh_cursor_shown_at > DSH_CURSOR_IDLE_SECONDS:
                self._dsh_cursor_visible = False
                self._dsh_cursor_target = None
                self._draw_dsh_cursor(0, 0, False)
                continue
            current = self._dsh_cursor_position or target
            dx, dy = target[0] - current[0], target[1] - current[1]
            if dx == 0 and dy == 0:
                continue
            step = max(1, int(max(abs(dx), abs(dy)) / 6))
            x = current[0] + max(-step, min(dx, step))
            y = current[1] + max(-step, min(dy, step))
            self._dsh_cursor_position = (x, y)
            self._draw_dsh_cursor(x, y, True)

    def _mouse_move(self, x: int, y: int) -> None:
        from Xlib.ext import xtest
        root = self.d.screen().root
        x = max(0, min(int(x), root.get_geometry().width - 1))
        y = max(0, min(int(y), root.get_geometry().height - 1))
        xtest.fake_input(self.d, 6, 0, 0, self.d.screen().root, x, y)  # MotionNotify
        self.d.sync()

    def pointer(self) -> tuple[int, int]:
        root = self.d.screen().root
        pointer = root.query_pointer()
        return pointer.root_x, pointer.root_y

    def _resolve_coordinates(self, params: dict[str, Any], window: Window) -> tuple[int, int]:
        if params.get("relative") is True:
            return (window.x + int(params["x"] * window.width / 1000),
                    window.y + int(params["y"] * window.height / 1000))
        return window.x + int(params["x"]), window.y + int(params["y"])

    def _target_window(self, params: dict[str, Any]) -> Window:
        return self.find_window(params["windowId"])

    def _activate(self, window: Window) -> None:
        self._dsh_cursor_target = None
        self._draw_dsh_cursor(0, 0, False)
        self._wmctrl("-i", "-a", f"0x{window.xid:x}")
        time.sleep(0.08)

    def activation_guard(self) -> None:
        try:
            from Xlib.ext import screensaver
            info = screensaver.query_info(self.d.screen().root)
            if info.idle < 400:
                raise NativeFailure("USER_ACTIVE", "Recent user input detected; no desktop input dispatched")
        except NativeFailure:
            raise
        except Exception:
            pass

    # ---- AT-SPI action bridge ---------------------------------------
    def _element_action(self, element: Element, action: str, argument: Any) -> bool:
        obj = element.object
        if obj is None:
            return False
        try:
            if action in ("invoke", "Invoke.Invoke", "press", "click-accessibility"):
                obj.queryAction().doAction(0)
                return True
            if action.startswith("setValue") or action == "Value.SetValue":
                obj.queryText().setText(str(argument))
                return True
            if action == "selectText" or action == "Text.SelectText":
                text = str(argument)
                full = obj.queryText().getText(0, -1)
                index = full.find(text)
                if index >= 0:
                    obj.queryText().setSelection(0, index, index + len(text))
                    return True
            if action == "toggle" or action == "Toggle.Toggle":
                obj.queryAction().doAction(0)
                return True
        except Exception:
            return False
        return False

    # ---- operation dispatch -----------------------------------------
    def perform(self, method: str, p: dict[str, Any]) -> Any:
        if method == "getCapabilities":
            return dict(CAPABILITIES)
        if method in ("listApps", "findApps"):
            return self.applications(int(p.get("maxAppMatches", 20)), p.get("query") if method == "findApps" else None)
        if method == "getApp":
            app = self.resolve_app(p["selector"])
            running = bool(app.get("isRunning"))
            executable = app.get("bundleId") or ""
            result = {"appHandle": app["id"], "name": app["name"], "bundleId": executable, "running": running,
                      "authorization": {"id": self.auth_id(app["name"], executable), "name": app["name"],
                                        "executablePath": executable or app["name"]}}
            if not running:
                result["path"] = executable
            self._apps[app["id"]] = app
            return result
        if method == "launchApp":
            app = self.resolve_app(p["appHandle"])
            path = app.get("bundleId") or app["name"]
            try:
                subprocess.Popen([path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            except OSError as exc:
                raise NativeFailure("LAUNCH_FAILED", f"Cannot launch {path}: {exc}") from exc
            time.sleep(0.4)
            return {"appHandle": p["appHandle"], "name": app["name"], "running": True}
        if method == "listWindows":
            rows = [w.describe() for w in self.app_windows(p["appHandle"])]
            if rows:
                return rows
            if p["appHandle"] == self.app_handle("VCLASS 桌面", os.getpid()):
                return [w.describe() for w in self.windows()]
            return []
        if method == "getState":
            return self.state(p["appHandle"], p.get("windowId"), int(p.get("maxElements", 2000)),
                              int(p.get("maxDepth", 25)), bool(p.get("includeMenus")))
        if method == "screenshot":
            return self.screenshot(self.find_window(p["windowId"]))
        if method == "activate":
            windows = self.app_windows(p["appHandle"])
            if not windows:
                raise NativeFailure("WINDOW_NOT_FOUND", "No window for application")
            self.activation_guard()
            self._activate(windows[0])
            return {"dispatched": True, "foregroundChanged": True}
        if method == "show":
            window = self.find_window(p["windowId"]) if p.get("windowId") else (self.app_windows(p["appHandle"]) or [None])[0]
            if window is None:
                raise NativeFailure("WINDOW_NOT_FOUND", "No window for application")
            self.activation_guard()
            self._wmctrl("-i", "-r", f"0x{window.xid:x}", "-b", "add,maximized_vert,maximized_horz")
            self._activate(window)
            return {"dispatched": True, "windowId": window.id, "foregroundChanged": True}
        if method == "listActions":
            return list(self.element(p).actions)
        if method == "getActionSchema":
            return {"type": "object", "properties": {"argument": {}}, "required": [], "additionalProperties": False}
        if method in ("invoke", "performAction"):
            element = self.element(p)
            action = p.get("action", "invoke")
            if self._element_action(element, action, p.get("argument")):
                return {"dispatched": True}
            # Accessibility action unavailable: send a real click at the element center.
            if element.width and element.height and element.width <= 10000 and element.height <= 10000:
                self.activation_guard()
                self._set_dsh_cursor(element.x + element.width // 2, element.y + element.height // 2, True, move_pointer=True)
                try:
                    self._fake_button(1, True)
                    self._fake_button(1, False)
                finally:
                    self._restore_pointer()
                return {"dispatched": True}
            raise NativeFailure("ACTION_UNAVAILABLE", f"Action {action} is not available for this element")
        if method == "setValue":
            element = self.element(p)
            if self._element_action(element, "setValue", p.get("value")):
                return {"dispatched": True}
            raise NativeFailure("ACTION_UNAVAILABLE", "Element does not support setValue")
        if method == "selectText":
            element = self.element(p)
            if self._element_action(element, "selectText", p.get("text")):
                return {"dispatched": True}
            raise NativeFailure("ACTION_UNAVAILABLE", "Element does not support selectText")
        if method == "toggleMouse":
            window = self._target_window(p)
            self._activate(window)
            button = BUTTONS[p["mouseButton"]]
            if p["direction"] == "down":
                self._fake_button(button, True)
                self._held_buttons.add(button)
            else:
                self._fake_button(button, False)
                self._held_buttons.discard(button)
            return {"dispatched": True}
        if method == "mouseMove":
            window = self._target_window(p)
            x, y = self._resolve_coordinates(p, window)
            self.activation_guard()
            self._set_dsh_cursor(x, y, True)
            return {"dispatched": True, "hoverRoute": "accessibility", "virtualCursor": True, "systemPointerMoved": False}
        if method == "click":
            window = self._target_window(p)
            x, y = self._resolve_coordinates(p, window)
            button = BUTTONS.get(p.get("mouseButton", "left"), 1)
            self.activation_guard()
            self._activate(window)
            self._set_dsh_cursor(x, y, True, move_pointer=True)
            hold_ms = int(p.get("holdMs", 0))
            count = int(p.get("clickCount", 1))
            for _ in range(count):
                self._fake_button(button, True)
                if hold_ms:
                    time.sleep(min(hold_ms, 5000) / 1000)
                self._fake_button(button, False)
            self._restore_pointer()
            return {"dispatched": True}
        if method == "typeText":
            window = self._target_window(p)
            self.activation_guard()
            self._activate(window)
            for character in p.get("text", ""):
                if character == "\n":
                    self._fake_key(self._keycode("Return"), True)
                    self._fake_key(self._keycode("Return"), False)
                    continue
                try:
                    code = self._keycode(character)
                    shift = character.isupper() or character in '~!@#$%^&*()_+{}|:"<>?'
                    shift_code = self._keycode("Shift_L")
                    if shift:
                        self._fake_key(shift_code, True)
                    self._fake_key(code, True)
                    self._fake_key(code, False)
                    if shift:
                        self._fake_key(shift_code, False)
                except NativeFailure:
                    continue
            return {"dispatched": True}
        if method == "paste":
            window = self._target_window(p)
            self.activation_guard()
            self._activate(window)
            try:
                import gi
                gi.require_version("Gtk", "3.0")
                from gi.repository import Gtk, Gdk
                clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
                clipboard.set_text(p.get("text", ""), -1)
                clipboard.store()
            except Exception as exc:
                raise NativeFailure("CLIPBOARD_FAILED", f"Clipboard unavailable: {exc}") from exc
            ctrl = self._keycode("Control_L")
            v = self._keycode("v")
            self._fake_key(ctrl, True)
            self._fake_key(v, True)
            self._fake_key(v, False)
            self._fake_key(ctrl, False)
            return {"dispatched": True}
        if method == "pressKey":
            window = self._target_window(p)
            self.activation_guard()
            self._activate(window)
            modifiers = self._modifier_codes(p.get("modifiers", []))
            for code in modifiers:
                self._fake_key(code, True)
            code = self._keycode(p["key"])
            self._fake_key(code, True)
            self._fake_key(code, False)
            for code in reversed(modifiers):
                self._fake_key(code, False)
            return {"dispatched": True}
        if method == "sendKeyEvent":
            window = self._target_window(p)
            self.activation_guard()
            self._activate(window)
            code = self._keycode(p["key"])
            self._fake_key(code, p["direction"] == "down")
            return {"dispatched": True}
        if method == "scroll":
            window = self._target_window(p)
            x, y = self._resolve_coordinates(p, window)
            self._activate(window)
            self._set_dsh_cursor(x, y, True, move_pointer=True)
            lines = int(p.get("deltaLinesY", 0))
            button = 4 if lines > 0 else 5
            for _ in range(min(abs(lines), 10)):
                self._fake_button(button, True)
                self._fake_button(button, False)
            self._restore_pointer()
            return {"dispatched": True}
        if method == "drag":
            window = self._target_window(p)
            x1, y1 = self._resolve_coordinates({"x": p["fromX"], "y": p["fromY"], "relative": p.get("relative")}, window)
            x2, y2 = self._resolve_coordinates({"x": p["toX"], "y": p["toY"], "relative": p.get("relative")}, window)
            self.activation_guard()
            self._activate(window)
            self._set_dsh_cursor(x1, y1, True, move_pointer=True)
            button = BUTTONS.get(p.get("mouseButton", "left"), 1)
            self._fake_button(button, True)
            steps = int(p.get("steps", 10))
            for step in range(1, steps + 1):
                ratio = step / steps
                self._set_dsh_cursor(int(x1 + (x2 - x1) * ratio), int(y1 + (y2 - y1) * ratio), True, move_pointer=True)
                time.sleep(min(int(p.get("durationMs", 300)), 5000) / 1000 / max(steps, 1))
            self._fake_button(button, False)
            self._restore_pointer()
            return {"dispatched": True}
        if method == "permissionStatus":
            return {"platform": "linux", "accessibility": True, "screenRecording": True,
                    "sessionLocked": False, "captureAvailable": True, "elevated": False,
                    "helper": {"path": sys.executable}}
        if method == "applicationIcons":
            return {}
        if method == "requestPermission":
            raise NativeFailure("PERMISSION_UNAVAILABLE", "Linux X11 does not require a permission prompt")
        if method == "openPermissionSettings":
            raise NativeFailure("PERMISSION_UNAVAILABLE", "Linux X11 has no permission settings panel")
        if method == "getHeldInputs":
            return {"keys": sorted(self._held_keys), "buttons": sorted(self._held_buttons)}
        if method == "releaseHeldInputs":
            for key in list(self._held_keys):
                self._fake_key(self._keycode(key), False)
            self._held_keys.clear()
            for button in list(self._held_buttons):
                self._fake_button(button, False)
            self._held_buttons.clear()
            self._dsh_cursor_target = None
            self._draw_dsh_cursor(0, 0, False)
            return {"released": True}
        raise NativeFailure("INVALID_ARGUMENT", f"Unsupported method {method}")


def pyatspi_coord_type(index: int):
    import pyatspi
    return pyatspi.DESKTOP_COORDS


def pyatspi_state_names(state_set: Any) -> list[str]:
    names = []
    for index in range(0, 32):
        if state_set.contains(index):
            names.append(f"state{index}")
    return names


def main() -> None:
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    desktop = LinuxDesktop()
    atexit.register(desktop.cleanup)
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        def _exit(signum, _frame, _desktop=desktop):
            try:
                _desktop.cleanup()
            finally:
                raise SystemExit(128 + int(signum))
        signal.signal(sig, _exit)
    threading.Thread(target=desktop._dsh_cursor_tick, daemon=True).start()
    stdout = sys.stdout
    lines = iter(sys.stdin.readline, "")
    while True:
        try:
            line = next(lines)
        except StopIteration:
            break
        if not line:
            break
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            stdout.write(json.dumps({"id": None, "error": {"code": "NATIVE_PROTOCOL", "message": "Invalid JSON"}}) + "\n")
            stdout.flush()
            continue
        if message.get("type") == "close":
            try:
                desktop._set_dsh_cursor(0, 0, False)
            except Exception:
                pass
            stdout.write(json.dumps({"type": "closed"}) + "\n")
            stdout.flush()
            break
        message_id = message.get("id")
        try:
            result = desktop.perform(message["method"], message.get("params", {}))
            frame = {"id": message_id, "result": result}
        except NativeFailure as exc:
            frame = {"id": message_id, "error": {"code": exc.code, "message": exc.message}}
        except (struct.error, ValueError) as exc:
            frame = {"id": message_id, "error": {"code": "INVALID_ARGUMENT", "message": f"{type(exc).__name__}: {exc}"}}
        except Exception as exc:
            frame = {"id": message_id, "error": {"code": "NATIVE_ERROR", "message": f"{type(exc).__name__}: {exc}"}}
        stdout.write(json.dumps(frame, ensure_ascii=False, separators=(",", ":")) + "\n")
        stdout.flush()
    desktop.cleanup()


if __name__ == "__main__":
    main()
