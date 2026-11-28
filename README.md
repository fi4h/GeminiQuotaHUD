# GeminiQuotaHUD

[![Release](https://img.shields.io/github/v/release/fi4h/GeminiQuotaHUD?style=flat-square&color=3b82f6)](https://github.com/fi4h/GeminiQuotaHUD/releases/latest) [![Downloads](https://img.shields.io/github/downloads/fi4h/GeminiQuotaHUD/total?style=flat-square&color=10b981)](https://github.com/fi4h/GeminiQuotaHUD/releases) [![License](https://img.shields.io/github/license/fi4h/GeminiQuotaHUD?style=flat-square&color=f59e0b)](LICENSE) ![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6?style=flat-square&logo=windows) ![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)

**简体中文** | [English](README_EN.md)

轻量、纯本地运行的 Windows 桌面半透明配额悬浮窗，用于实时监测 **Antigravity IDE** 本地模型配额池与 **Gemini 网页版 PRO** 官方用量，同时提供独立代理测速、真实出口 IP 归属地预警、24 小时消耗趋势曲线与轻量硬件状态监控。

## 核心特性

- **IDE / 网页双端配额监控**
  - 自动探测本机运行的 Antigravity IDE Language Server，只读查询各模型池（5h / Weekly）剩余比例、重置倒计时、小时级燃烧率及预计耗尽时长（ETA）。
  - 配合内置自动生成的油猴脚本，从 `gemini.google.com/usage` 安全同步官方「当前用量」与「每周限额」。
- **独立代理测速与真实出口 IP 归属地预警**
  - 支持 HTTP / SOCKS5 独立代理配置（强制 `trust_env=False`，不受系统环境变量代理干扰），实时检测 Google `generate_204` 延迟。
  - 自动探测 Clash / Mihomo 当前落地节点，并周期性核验真实出口 IP 归属地；命中受限地区时在顶栏与 Tooltip 标红预警。
- **透明发光圆环系统托盘**
  - 原生绘制透明背景四态发光进度圆环（绿 / 黄 / 红 / 灰），支持自由切换托盘进度源（网页版当前剩余、IDE 最低剩余、IDE Gemini 5h、IDE Claude/GPT 5h）。
- **优雅的桌面交互体验**
  - **折叠迷你条**：一键收起为单行紧凑状态条。
  - **贴边自动隐藏**：贴近屏幕上边缘或右边缘时自动缩进仅留 6px 提示条，鼠标悬停即滑出。
  - **实时透明度调节**：在标题栏或迷你条滚动鼠标滚轮，或拖动设置面板滑块即可实时预览 30%–100% 不透明度。
  - **全局热键与智能避让**：默认 `Alt+J` 全局呼出/隐藏；支持鼠标穿透与前台全屏游戏/视频自动避让隐藏。
- **24 小时趋势曲线 & 双行硬件状态栏**
  - 纯 PySide6 `QPainter` 抗锯齿绘制 24h 配额变化折线图弹窗，支持悬停十字准星读数。
  - 可按需开启双行硬件状态栏，展示 CPU 占用、NVIDIA GPU 温度/显存/功耗以及 Ollama / KoboldCpp / LM Studio 本地大模型运行状态。
- **智能提醒与开机自启**
  - 支持低水位警报、5h 配额回满 & 即将重置倒计时提醒与 Windows 轻提示音；支持写入 `HKCU` 注册表随 Windows 开机自启（无需管理员权限）。

## 界面预览

|         主悬浮窗 & 迷你条          |          24h 消耗趋势曲线           |              设置面板              |
| :--------------------------------: | :---------------------------------: | :--------------------------------: |
| ![主悬浮窗](docs/screenshots/hud_main.png) | ![趋势曲线](docs/screenshots/chart_24h.png) | ![设置面板](docs/screenshots/settings.png) |

## 开箱使用步骤（绿色免安装版）

1. 从 GitHub [Releases](https://github.com/fi4h/GeminiQuotaHUD/releases/latest) 下载 `GeminiQuotaHUD_win64.zip`，将压缩包内的**完整文件夹**解压到一个**独立可写目录**中，进入解压后的 `GeminiQuotaHUD` 文件夹，双击其中的 `GeminiQuotaHUD.exe` 运行（**注意：请勿单独将 `GeminiQuotaHUD.exe` 拖离同级的 `_internal` 文件夹**；所有运行时文件均生成在 `.exe` 同级目录下，支持绿色便携运行）。
2. 首次启动会自动在 `GeminiQuotaHUD.exe` 同级目录创建：
   - `config.json`（自动生成全新随机 `local_token`）
   - `history.db`（本地 SQLite 历史曲线数据库）
   - `userscript/gemini_tracker.user.js`（已自动填入本机端口与随机 Token 的油猴脚本）
3. 在浏览器中安装 **Tampermonkey（篡改猴）** 扩展，右键系统托盘图标选择 **「📜 导出/查看已填密油猴脚本」**（或直接打开同级 `userscript/gemini_tracker.user.js`），将该脚本导入并启用。
4. 打开或刷新 [https://gemini.google.com/usage](https://gemini.google.com/usage)，页面右下角出现 `🟢 已同步到 HUD` 胶囊提示即表示网页端配额联动完成。
5. 右键托盘图标或点击 HUD 顶部 `⚙` 按钮，可配置独立代理、托盘显示源、全局热键、硬件状态栏及 **「随 Windows 开机自动启动」**。

## 源码运行与自行打包

### 环境要求

- Windows 10 / 11
- Python 3.11+（推荐 3.12+）

### 源码运行

```bash
git clone https://github.com/fi4h/GeminiQuotaHUD.git
cd GeminiQuotaHUD
pip install -r requirements.txt
python main.py
```

如需无控制台窗口后台运行，可使用：

```bash
pythonw main.py
```

### 一键打包绿色版与 Release 压缩包

```bash
pip install -r requirements.txt
pip install pyinstaller
build.bat
```

打包完成后可在 `dist\GeminiQuotaHUD\GeminiQuotaHUD.exe` 获取绿色目录版可执行程序，并自动生成可直接上传至 Releases 的压缩包 `dist\GeminiQuotaHUD_win64.zip`。

## 安全与杀毒软件误报说明

- **为何可能触发误报**：本工具完全开源、纯本地运行，绝不触碰任何账号密码或浏览器敏感凭据。由于个人开源项目未购买商业数字签名，且程序包含 **Win32 全局热键监听**（`RegisterHotKey`）与可选的 **开机自启注册表写入**（`HKCU\Software\Microsoft\Windows\CurrentVersion\Run`），部分杀毒软件（如 Windows Defender、卡巴斯基等）可能对 PyInstaller 打包的可执行文件触发启发式误报。
- **推荐处理方式**：
  1. **加入白名单 / 受信任应用**：在杀毒软件设置中，将解压后的 `GeminiQuotaHUD` 程序目录加入排除项或受信任列表后再运行。
  2. **自行本地编译验证**：欢迎直接审阅本仓库源码，克隆后安装依赖并运行 `build.bat` 在本地自行编译打包使用。

## 隐私与安全声明

- **纯本地存储与零遥测**：`config.json`、`history.db` 及导出的油猴脚本全部保存在程序本地同级目录，绝不向任何第三方收集或上报您的对话内容、账号凭据或配额历史。
- **回环鉴权隔离**：内置本地 HTTP 接收服务仅绑定 `127.0.0.1`，首次在干净环境启动时自动通过 `secrets.token_hex(16)` 生成 32 位随机 `local_token`，所有数据写入接口均强制校验 `X-HUD-Token` 请求头。
- **只读探测与显式直连**：Antigravity IDE 查询仅通过只读本地 Connect-RPC 执行；缓存管理仅做体积统计与资源管理器目录直达，绝不自动清理或删除用户文件；代理延迟与出口 IP 归属地核验仅在本地代理启用时按需低频发起。

## License

本项目采用 [MIT License](LICENSE) 开源。
