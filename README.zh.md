# dsh-computer-use-linux-x11

面向 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) 的 Linux X11 原生 Computer Use 提供器。安装并启用后，DSH 可以通过本地 Python helper 控制这台 Linux 桌面：X11/XTest 负责模拟输入与窗口截图，可用的应用通过 AT-SPI 提供无障碍树。

> 实验性功能：模拟输入可能影响你自己正在进行的鼠标和键盘操作。DSH 优先使用无障碍动作；仅当动作需要系统输入时才发送 XTest 事件，请先用 DSH 的 Computer Use 权限确认目标应用。

## 它如何工作

- helper 通过 stdio 上的 JSONL 协议与 DSH 通信，不监听端口。
- `cua-linux` provider 只在 Linux 上启用；非 Linux 主机会自动禁用。
- 优先读取 AT-SPI 无障碍树并调用无障碍动作；失败时才回退到坐标点击与系统输入。
- DSH 的鼠标移动通过独立的蓝色虚拟光标显示，不移动你真实系统指针；点击/按键事件仍会作用于目标窗口，请避免操作期间同时使用鼠标键盘。
- 目标应用需要在 DSH 的 Computer Use 授权提示中被允许（会话内或持久授权）后，helper 才会执行观察或输入。Linux X11 本身没有系统权限设置面板。

## 要求

- Linux X11 会话（Wayland 需要兼容层，例如 XWayland）
- Node.js `^24.22.3 || >=26.13.1`，DSH `>=0.2.3-alpha.4 <0.3.0-0`
- Python 3 与 `python-xlib`（`python3 -m pip install python-xlib`）
- `wmctrl`
- AT-SPI（`pyatspi`）可选，用于更丰富的元素观察
- 虚拟光标叠加层还需要 Pillow（`python3 -m pip install pillow`）与 X11 Shape 扩展；缺少时输入仍可工作，但可能看不到蓝色虚拟光标
- 部分 Linux 发行版的 `pyatspi` 包采用 GPL-3.0-or-later 许可证；若随插件一起分发，请检查该包许可证

## 安装

```sh
dsh plugin --profile web add github:BoredTape/dsh-computer-use-linux-x11
```

安装后需要在 DSH 中启用/重载插件。bundle patch 会插入 `cua-linux` 提供器层，并在非 Linux 平台自动禁用。配置字段为共享 CUA 字段加上 `helperPath`、`timeoutMs`、`connectTimeoutMs`、`screenshotTimeoutMs`、`axTimeoutMs`、`graceMs`、`textEventIntervalMs`。

然后让 DSH 选中目标应用：首次访问某个应用时，DSH 会显示 Computer Use 授权提示；请确认允许该应用，或使用 DSH 的权限管理进行持久授权。Linux helper 不会弹出系统权限窗口。

## 本地验证

```sh
npm install
npm run smoke
npm run test:cursor-cleanup
```

smoke 会启动 helper，调用 `getCapabilities` 与 `listApps`，并断言平台为 `linux`。

`test:cursor-cleanup` 会验证蓝色虚拟光标的清理：模拟一次鼠标移动后出现光标，然后向 helper 发送 `SIGTERM`，确认覆盖窗口没有残留在桌面上。该测试需要可用的 X11 会话（`DISPLAY` 与 `XAUTHORITY`）。虚拟光标最多停留 30 秒；即使任务被中途打断，光标也会自动隐藏，helper 退出时会再次清理。

## 布局

- `src/index.ts` — DSH provider 入口（`CuaBackend`、helper 进程通道）
- `src/guidance.ts` — 基于共享 CUA guidance 的 Linux 平台说明
- `src/cua_linux_helper.py` — 优先使用标准库的 JSONL helper；按需导入 Xlib、XTest、pyatspi
- `cordis.patch.yml` — 安装 provider 层的 DSH bundle patch
- `scripts/build.mjs` — 将 TypeScript 去除类型生成 `lib/*.js`，并复制 helper

`lib/` 构建产物已提交，便于 GitHub 源码安装时无需构建步骤；`prepack` 会在发布前自动重新生成。

## 许可

MIT，见 `LICENSE`、`NOTICE`、`THIRD_PARTY_LICENSES.md`。
