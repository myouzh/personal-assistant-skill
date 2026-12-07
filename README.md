<div align="center">

# AI私人助理 · 本地项目与目标看板

**在本机管理项目进度、个人目标和每日任务，让网页与 Agent 使用同一份工作记录。**

![Agent Skill](https://img.shields.io/badge/type-Agent%20Skill-7544b5)
![Local dashboard](https://img.shields.io/badge/dashboard-local-146d57)
![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-255bb5)
![SQLite](https://img.shields.io/badge/storage-SQLite-9b4516)

[English](README.en.md) · [下载 ZIP](https://github.com/myouzh/personal-assistant-skill/archive/refs/heads/main.zip)

</div>

**目录** · [它做什么](#它做什么) · [界面预览](#界面预览) · [快速开始](#快速开始) · [支持的平台](#支持的平台) · [支持的 Agent](#支持的-agent) · [扫描状态](#扫描状态) · [数据与交接](#数据与交接) · [仓库结构](#仓库结构)

## 它做什么

把本地项目进度、个人目标和每日任务放到同一张看板。第一次使用时，Skill 会先说明它采集什么、能帮你做什么，再请你选择一个 Git 仓库或包含多个项目的目录。之后你可以在网页上排任务，也可以让本地 Agent 读取同一份状态、记录成果和调整计划。

## 看板入口

| 入口 | 可以做什么 |
| --- | --- |
| **今日工作台** | 查看待办和当天活动，按目标优先级挑选推荐任务。已有排期的推荐可以改到今天，沿用原任务。未完成的过期任务自动顺延到今天，并显示累计顺延天数。 |
| **我的目标** | 记录完成标准、优先级、最终期限、下一步和里程碑。 |
| **工作日历** | 按天查看任务与活动，查看 AI 会话摘要、周回顾和年终总结。同一会话每天归为一条记录，可关联任务并记录经核对的成果。周报分别显示手动改期与自动顺延。 |
| **项目总览** | 查看项目阶段、最近成果、阻塞和下一步，以及文件夹大小、文件最近修改时间与最近工作活动日期。 |
| **扫描状态** | 查看导入数量和失败原因，选择来源、回看天数或清除会话。 |
| **技能清单** | 查看本机安装的技能和共用的 `SKILL.md` 入口，辨别各客户端同名说明的差异。 |

## 界面预览

以下截图来自运行中的看板，展示虚构项目、任务和活动。

**今日工作台** · 查看本周安排、当天任务和按目标推荐的下一步。

![今日工作台示例，展示本周安排、今日任务、目标推荐和年度活动热力图](docs/images/today.png)

**工作日历** · 点击日期查看当天的任务、成果和 AI 会话摘要。

![工作日历示例，展示年度活动热力图和所选日期的任务与活动明细](docs/images/calendar.png)

## 快速开始

1. 从 GitHub 下载并解压源码 ZIP，或用 Git 克隆公开仓库。 [下载 ZIP](https://github.com/myouzh/personal-assistant-skill/archive/refs/heads/main.zip)

   ```sh
   git clone https://github.com/myouzh/personal-assistant-skill.git
   ```

2. 按下方的 [Agent 安装表](#支持的-agent) 把整个 `personal-assistant/` 放入对应客户端的技能目录。请一并复制 `assets/app/`，其中包含看板程序。新开会话后调用 Skill，例如在 Codex 中输入：

   > $personal-assistant 帮我初始化AI私人助理，先告诉我怎么用，再让我选项目。

3. 选定本机目录。选 Git 仓库根目录时，仓库作为一个项目。选多个项目的共同上级目录时，每个一级子目录作为独立项目。
4. Skill 会在选定地址下生成 `个人助理/`，核对扫描结果，并启动看板。默认打开 [本地工作台](http://127.0.0.1:8765/)。
5. 首次使用可在「我的目标」添加一个要完成的成果和验收标准，再到「今日工作台」把一项推荐排进今天。结束工作时记录成果，之后可在工作日历回顾。

### 从终端启动

以下命令从下载后的仓库目录运行，请先替换示例路径。

**macOS**

```sh
python3 personal-assistant/assets/app/assistantctl.py init --root "/Users/you/Projects/my-repo"
python3 "/Users/you/Projects/my-repo/个人助理/assistantctl.py" serve --open
```

**Windows PowerShell**

```powershell
py -3 .\personal-assistant\assets\app\assistantctl.py init --root 'D:\Projects\my-repo'
py -3 'D:\Projects\my-repo\个人助理\assistantctl.py' serve --open
```

端口已占用时，在 `serve --open` 后加上 `--port 8766`，并使用输出的网址。手动启动的服务可在终端按 Ctrl+C 停止。服务运行时每约一分钟扫描一次，「扫描目录」可手动刷新。

### 升级已有安装

先停止正在运行的看板。从新版 Skill 目录运行：

```sh
python3 personal-assistant/assets/app/assistantctl.py upgrade --root "/原项目根目录"
```

Windows 使用 `py -3` 或可用的 `python`。升级会将旧程序和 SQLite 快照备份到安装目录的 `backups/`，现有数据库继续在原位置使用。用原入口重启，并用 `assistantctl --version` 核对版本。

## 支持的平台

| 平台 | 运行方式 | 验证范围 |
| --- | --- | --- |
| **macOS** | Python 3.9+、Git 和现代浏览器。可用终端启动，也可双击 `打开个人助理.command`。 | 已验证全新安装、中文及空格路径、单仓库和多项目目录、重复初始化和五个网页入口。 |
| **Windows** | Python 3.9+、Git for Windows 和现代浏览器。可用 PowerShell 启动，也可双击 `打开个人助理.cmd`。 | 提供 Windows 启动脚本和登录自启命令，尚待 Windows 实机验证。 |
| **Linux** | Python CLI 可作为尝试入口。 | 尚未做端到端验证，登录自启仅实现了 macOS 和 Windows 两种入口。 |

看板使用 Python 标准库和 SQLite，无需安装 Python 第三方包。Agent 调用模型时按各客户端自身的环境运行。看板默认监听本机 `127.0.0.1`。

## 支持的 Agent

| Agent | 使用方式 | 会话同步 |
| --- | --- | --- |
| **Codex（本地）** | 将完整的 `personal-assistant/` 放到 `~/.agents/skills/`，调用 `$personal-assistant`。 [Codex Skills 文档](https://developers.openai.com/codex/skills) | 读取本机 Codex 会话索引和会话日志，按选定项目范围导入可见消息。 |
| **Claude Code（本地）** | 将完整的 `personal-assistant/` 放到 `~/.claude/skills/`，调用 `/personal-assistant`。 [Claude Code Skills 文档](https://code.claude.com/docs/en/skills) | 读取本机 Claude Code 会话日志，按选定项目范围导入可见消息。 |
| **Cursor、Gemini CLI、CodeBuddy 或其他本地 Agent** | 能访问项目文件和运行本机命令时，可显式读取 Skill 或已安装工作区中的 `个人助理/AGENTS.md`，通过同一 CLI 协作。 | 技能清单可读取这些客户端的本机技能目录，原生 Skill 调用和会话导入尚未验证。 |
| **远程或云端 Agent** | 需要实际访问同一安装目录并能运行其 CLI。 | 本机路径和会话文件需要由运行环境提供。 |

会话导入按本机格式与选定工作区识别。已支持 Codex、Claude Code、WorkBuddy 和带工作目录的 Antigravity 本机记录，豆包工作可手动导入 JSONL。工具输出和内部推理不进入摘要。各客户端的 Skill 发现、工具权限和登录状态由客户端管理。

## 扫描状态

每个来源显示累计导入数量、上次成功扫描时间和当前说明。Git 以提交计数，各会话来源以会话日记录计数。回看天数以今天为第一天，0 表示全部历史。改变范围后，新导入受范围限制，已有记录仍可查看。

| 来源 | 导入范围 |
| --- | --- |
| Git、Codex、Claude Code | 默认开启，读取纳管目录的 Git 历史与可归属工作区的本机会话。 |
| WorkBuddy | 可选，读取 `~/.workbuddy/projects/*/*.jsonl` 中可归属项目的消息。 |
| Antigravity | 可选，读取 Desktop、IDE 或 CLI 的本地索引和 JSONL。会话须带可核对的本地工作目录。 |
| 豆包工作 | 可选手动导入。将整理好的会话 JSONL 放入 `个人助理/imports/doubao/`。 [字段格式](personal-assistant/assets/app/AGENTS.md#扫描状态与会话清理) |

清除会话时选择来源并确认。助理会清除对应的会话、摘要及引用，再暂停该来源；原始日志、备份和已确认成果保留。重新启用后可按当时的回看设置导入。

## 数据与交接

- 本地运行数据位于 `个人助理/assistant.sqlite3`，助理定期更新 `个人助理/当前状态.md`。Git 仓库内首次生成的助理目录默认由 Git 忽略。
- 网页和 Agent 共用同一数据库。后续 Agent 可从 `个人助理/AGENTS.md` 开始，执行 `assistantctl status` 读取交接、`assistantctl show --day YYYY-MM-DD` 查看指定日期、`assistantctl skills` 查看技能入口。写入接口和示例见 [完整操作说明](personal-assistant/assets/app/AGENTS.md)。
- 项目扫描读取 Git、日报和文件元数据。**最近更新**是目录内的最后修改时间，**最近活动**是有工作记录的最后一天。
- 工作日期和复盘使用上海时间。周报在周日 20:00 首次生成，年报在 12 月 31 日 20:00 首次生成。此前年度总结显示「正在收集中…」。
- 迁移时先关停服务，再复制整个 `个人助理/` 目录并保留项目相对位置。重复初始化会保留原有目标、任务和历史。

## 仓库结构

```text
personal-assistant/
├── SKILL.md        首次选择仓库及日常协作的 Agent 指令
└── assets/app/     可独立运行的看板、CLI、跨平台启动脚本和验收测试
```

[查看 Skill 指令](personal-assistant/SKILL.md) · [查看完整操作说明](personal-assistant/assets/app/AGENTS.md)
