# dsh-cua-linux-x11

面向 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) 的 Linux X11 原生 Computer Use 提供器。本地 Python helper 通过 stdio 上的 JSONL 协议与 DSH 通信：X11/XTest 负责模拟输入与窗口截图，可用的应用通过 AT-SPI 提供无障碍树。

> 实验性功能：系统输入可能打断你自己的鼠标键盘操作。优先使用无障碍动作，并在启用系统输入前检查 DSH 的 Computer Use 权限。

## 要求

- Linux X11 会话（Wayland 需要兼容层）
- Node.js `^24.22.3 || >=26.13.1`，DSH `>=0.2.3-alpha.4 <0.3.0-0`
- Python 3 与 `python-xlib`（`python3 -m pip install python-xlib`）
- `wmctrl`
- 部分 Linux 发行版的 `pyatspi` 包采用 GPL-3.0-or-later 许可证；若随插件一起分发，请检查该包许可证。
- AT-SPI（`pyatspi`）可选，用于更丰富的元素观察

## 从源码安装

```sh
dsh plugin --profile web add github:BoredTape/dsh-cua-linux-x11
```

安装后在 DSH 中启用/重载插件。bundle patch 会插入 `cua-linux` 提供器层，并在非 Linux 平台自动禁用。配置字段为共享 CUA 字段加上 `helperPath`、`timeoutMs`、`connectTimeoutMs`、`screenshotTimeoutMs`、`axTimeoutMs`、`graceMs`、`textEventIntervalMs`。

## 本地验证

```sh
npm install
npm run smoke
```

smoke 会启动 helper，调用 `getCapabilities` 与 `listApps`，并断言平台为 `linux`。

`lib/` 构建产物已提交，便于 GitHub 源码安装时无需构建步骤；`prepack` 会在发布前自动重新生成。

## 许可

MIT，见 `LICENSE`、`NOTICE`、`THIRD_PARTY_LICENSES.md`。
