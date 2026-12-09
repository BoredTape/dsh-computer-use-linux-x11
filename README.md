# dsh-computer-use-linux-x11

Linux X11 native Computer Use provider for [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness). It runs a local Python helper that speaks the DSH native JSONL protocol over piped stdio, using X11/XTest for simulated input, window screenshots, and AT-SPI for accessibility trees where available.

> Experimental: DSH uses a separate blue virtual cursor and does not move your real system pointer, but simulated clicks and keystrokes still act on the target window. Avoid using your own mouse and keyboard while an action runs. Prefer accessibility actions and approve the target app in DSH Computer Use permissions.

## Requirements

- Linux with an X11 session (Wayland sessions need an X11 compatibility path)
- Node.js `^24.22.3 || >=26.13.1`, DSH `>=0.2.3-alpha.4 <0.3.0-0`
- Python 3 with `python-xlib` (`python3 -m pip install python-xlib`)
- `wmctrl`
- Some Linux distributions package `pyatspi` under GPL-3.0-or-later; check the package license if you redistribute it with this plugin.
- AT-SPI (`pyatspi`) is optional and improves element-level observation
- Pillow (`python3 -m pip install pillow`) and the X11 Shape extension are needed for the virtual cursor overlay; input still works without them, but the overlay may be invisible

## Install from source

```sh
dsh plugin --profile web add github:BoredTape/dsh-computer-use-linux-x11
```

Then enable/reload the plugin in DSH. The bundle patch inserts a `cua-linux` provider layer, gated off automatically on non-Linux hosts. On the first observation or input for an app, approve the DSH Computer Use permission prompt (session-scoped or persistent); the Linux helper has no system permission dialog. Configuration fields are shared CUA fields plus `helperPath`, `timeoutMs`, `connectTimeoutMs`, `screenshotTimeoutMs`, `axTimeoutMs`, `graceMs`, and `textEventIntervalMs`.

DSH mouse moves are shown with a separate blue virtual overlay cursor and do not move the real X11 pointer; clicks and keys still go to the target window, so avoid using your own input devices while an action runs.

## Local verification

```sh
npm install
npm run smoke
```

The smoke test starts the bundled helper, calls `getCapabilities` and `listApps`, and checks that the platform is `linux`.

## Layout

- `src/index.ts` — DSH provider entry (`CuaBackend`, helper process channel)
- `src/guidance.ts` — Linux platform guidance derived from the shared CUA guidance
- `src/cua_linux_helper.py` — stdlib-first JSONL helper; imports Xlib/XTest/pyatspi lazily
- `cordis.patch.yml` — DSH bundle patch installing the provider layer
- `scripts/build.mjs` — strips TypeScript types into `lib/*.js` and copies the helper

Built artifacts in `lib/` are committed so GitHub source installs work without a build step. `prepack` regenerates them before publishing.

## License

MIT. See `LICENSE`, `NOTICE`, and `THIRD_PARTY_LICENSES.md`.
