# 连点器 · LianDianQi

[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-red.svg)](LICENSE)
![Platform: Windows](https://img.shields.io/badge/platform-Windows%2010%2F11%20x64-0078D6)
![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB)
[![GitHub](https://img.shields.io/badge/GitHub-Myx00x%2FlianDianQi-181717?logo=github)](https://github.com/Myx00x/lianDianQi)

一个 Windows 桌面连点器，支持**连按键盘**、**连点鼠标**、**运行金舟鼠标宏**三种任务；同时运行多个任务时互不抢键、互不踩鼠标。带托盘常驻、应用特化、打字保护、全局暂停、急停和金舟守护。

> 当前版本：v2.3.19（自研连点器部分）
>
> 本仓库只包含自研连点器的源码与测试。金舟鼠标连点器是第三方软件，本仓库不包含、也不分发它的程序、资源或反编译内容；要使用「金舟宏 / 金舟守护」请自行安装正版金舟。

## 特性

- **三种任务**：连按键盘、连点鼠标（左/中/右键、滚轮、侧键）、执行金舟宏 `.jzs`；每种任务独立保存参数、热键和开关。
- **高精度调度**：`perf_counter` 绝对时间表 + 10ms 轮询按住状态；避免 `Sleep` 累加误差。
- **多任务并发**：同键按任务持有 `key_guard`，同鼠标键持有 `button_guard`，光标移动用 `cursor_guard`；不同键/不同鼠标键可并行。两个任务共用同一键时后到的等待，不会互相抬频。
- **应用特化**：同一个热键可按当前前台窗口的 exe 分流到不同任务；没选特化应用的任务是默认项。按热键瞬间抓前台快照，不让延迟分错任务。
- **选应用快捷键**：打开「特化应用」弹窗后切到目标窗口，按一下快捷键即可选中；默认 `↓`，可改绑。
- **打字保护**：每个任务独立开关（默认开）。读取焦点控件的 IMM 输入法打开状态/中文模式预判「输入法该出现」，组字窗可见兜底；打字时按住连点和任务热键自动让路，切英文或游戏未启用输入法时恢复。
- **抑制键、组合键、鼠标侧键**：每个任务的触发键/按住键/抑制键均支持；按住抑制键时不会误触发。
- **全局暂停与急停**：暂停键会停止并锁住全部入口，再按一次恢复；急停只停不锁。
- **托盘与单实例**：关闭窗口收托盘；命名互斥量保证单实例。
- **自动权限**：exe 以 `asInvoker` 启动，先尝试用 Windows 计划任务以最高权限启动，首次无任务时回退 UAC；用于向管理员权限运行的游戏发键。
- **找图/找字**：基于 Windows OCR 和屏幕区域识别，供宏步骤使用；支持百分比门槛。
- **金舟守护**：可选监控 `JZMouseClick.exe`，异常退出时自动重启；失控时可由急停热键强杀并重启。

## 目录

```text
lianDianQi/
├─ LICENSE                 MITNC-1.0（MIT + NO CLAUDE）
├─ README.md
├─ requirements.txt        运行依赖
├─ requirements-dev.txt    打包依赖
└─ 源码/
   ├─ 连点器.py            程序入口/提权/单实例
   ├─ icon.ico
   ├─ app/                 界面、调度、输入、OCR、金舟宏等模块
   ├─ tests/               单元/集成/界面测试
   └─ build/连点器.spec     PyInstaller 打包配置
```

## 快速开始

Windows 安装包见 [Releases](https://github.com/Myx00x/lianDianQi/releases)，安装无需管理员权限。

环境：Windows 10/11 x64、Python 3.12+（含 tkinter）。

```powershell
py -3.12 -m venv venv
.\venv\Scripts\pip install -r requirements.txt
.\venv\Scripts\python .\源码\连点器.py
```

- 首次运行如果还没建好提权计划任务，会请求一次管理员权限；之后由计划任务无提示提权。
- 调试时不想提权可加 `--no-elevate`（部分需要管理员权限的功能会受限）。
- 默认配置写在程序目录的 `config.json`，不要把它提交进 Git。

### 打包

```powershell
.\venv\Scripts\pip install -r requirements-dev.txt
cd .\源码\build
..\..\venv\Scripts\pyinstaller .\连点器.spec
```

产物在 `源码\build\dist\`。安装包脚本/产物不在仓库内，发布版见 [Releases](https://github.com/Myx00x/lianDianQi/releases)。

## 测试

测试位于 `源码\tests\`，在含桌面的 Windows 会话下运行（建议先退出正在运行的连点器，避免占用全局热键）：

```powershell
$env:PYTHONIOENCODING = "utf-8"
.\venv\Scripts\python .\源码\tests\selftest.py
.\venv\Scripts\python .\源码\tests\typing_guard_test.py
.\venv\Scripts\python .\源码\tests\concurrency_test.py
.\venv\Scripts\python .\源码\tests\specialize_test.py
```

- `macrotest.py` 的真实宏用例默认在本地不存在 `D:\桌面\联机匹配无识别+自动进入V4.jzs` 时自动跳过；可用环境变量 `LDQ_MATCH_MACRO` 指向你的测试宏。
- `selftest.py` 可用 `LDQ_TEST_MACRO` 指定解析用例的 `.jzs`，不存在时自动跳过。
- `uitest.py`、`app_pick_e2e.py`、`pausetest.py`、`killtest.py` 等会创建真实窗口/占用热键；跑之前请先备份并关闭连点器主程序。
- 部分依赖 Windows OCR 的用例在缺少对应语言包或 OCR 不可用时会跳过/失败，这与本机系统组件有关。

## 说明与限制

- 输入注入依赖 Windows `SendInput` / 低级钩子；如果目标游戏以管理员运行，请确保连点器也以管理员运行（本程序的计划任务会自动处理）。
- 游戏对高频输入有自己的处理/限速，连点器保证的是发送端的时间表；能否达到期望的游戏内效果还取决于游戏帧率和输入处理。
- 「金舟宏」解析器支持作者实测过的动作集合；不同金舟版本的宏格式可能变化。
- 本项目仅供个人学习与自动化效率用途；请遵守目标软件/游戏的服务条款。

## 许可证

本项目采用 **MITNC-1.0（MIT + NO CLAUDE License）**，全文见 [LICENSE](LICENSE)。

它是 source-available 许可：在保留版权与许可声明、并继续受第 2 条约束的前提下，可自由使用、修改、分发和商用；Anthropic 及其关联方、代理人和自动化管线被排除在授权之外。该许可不是 OSI 认可的开源许可，也不属于 Creative Commons 的「非商业」许可。
