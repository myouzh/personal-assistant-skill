<div align="center">

# Personal Assistant · Local Project and Goal Dashboard

**Manage project progress, personal goals, and daily tasks on your machine, with one shared record for the browser and your AI agents.**

![Agent Skill](https://img.shields.io/badge/type-Agent%20Skill-7544b5)
![Local dashboard](https://img.shields.io/badge/dashboard-local-146d57)
![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-255bb5)
![SQLite](https://img.shields.io/badge/storage-SQLite-9b4516)

[简体中文](README.md) · [Download ZIP](https://github.com/myouzh/personal-assistant-skill/archive/refs/heads/main.zip)

</div>

**Contents** · [What it does](#what-it-does) · [Dashboard preview](#dashboard-preview) · [Quick start](#quick-start) · [Platforms](#supported-platforms) · [Agents](#supported-agents) · [Scan status](#scan-status) · [Data and handoff](#data-and-handoff) · [Repository layout](#repository-layout)

## What it does

Personal Assistant is a local dashboard for tracking what you want to achieve, what you plan to do today, and what work you have already recorded. On first use, the skill explains the data it reads and asks you to select a local Git repository or a directory containing multiple projects. The dashboard interface currently uses Simplified Chinese.

| Dashboard page | What you can do |
| --- | --- |
| **Today · 今日工作台** | Review tasks and activity. Pick recommendations ranked by goal priority or move an existing task to today. Unfinished overdue tasks roll forward to today, with the number of days shown. |
| **Goals · 我的目标** | Set completion criteria, priorities, deadlines, next steps, and milestones. |
| **Calendar · 工作日历** | Inspect tasks and activity by date. Link AI conversation summaries to tasks and record verified outcomes. Weekly reviews distinguish manual rescheduling from automatic deferrals. |
| **Projects · 项目总览** | See project status, results, blockers, next steps, folder size, last filesystem modification, and last recorded activity. |
| **Scan status · 扫描状态** | Check import totals, missing records, source selection, lookback, and conversation cleanup. |
| **Skills · 技能清单** | Find installed skill entry points and compare same-name skill descriptions across local clients. |

## Dashboard preview

These screenshots show the running dashboard populated with fictional projects, tasks, and activity.

**Today** · See the week's schedule, today's tasks, and suggested next steps based on goals.

![Today dashboard with sample tasks, goal recommendations, and an annual activity heatmap](docs/images/today.png)

**Calendar** · Select a date to review its tasks, results, and AI conversation summaries.

![Calendar with an annual activity heatmap and tasks and activity for a selected date](docs/images/calendar.png)

## Quick start

1. Download and extract the ZIP, or clone the public repository. [Download ZIP](https://github.com/myouzh/personal-assistant-skill/archive/refs/heads/main.zip)

   ```sh
   git clone https://github.com/myouzh/personal-assistant-skill.git
   ```

2. Copy the entire `personal-assistant/` folder to your client's skills directory, including `assets/app/`. See the [agent installation table](#supported-agents). Start a new session and invoke the skill. For example, in Codex:

   > $personal-assistant Help me set up the dashboard. Explain what it does and let me choose a local repository.

3. Select the root of a local Git repository to track it as one project. To track multiple projects, select their common parent folder. Its immediate subdirectories are treated as separate projects.
4. The skill creates a `个人助理/` directory inside the selected folder, checks the first scan, and starts the dashboard. [Open the default local dashboard](http://127.0.0.1:8765/)
5. Add a goal with a measurable completion criterion in **Goals**, schedule a suggestion in **Today**, and record the result when you finish.

### Start from the terminal

Run these examples from the downloaded repository and replace the sample project path.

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

If the default port is in use, add `--port 8766` to the start command and open the URL it prints. Press Ctrl+C in the terminal to stop the service. While it is running, the assistant scans about once a minute. **扫描目录** runs a scan on demand.

### Upgrade an existing installation

Stop the dashboard, then run the new skill bundle against the original project root:

```sh
python3 personal-assistant/assets/app/assistantctl.py upgrade --root "/path/to/original-project"
```

On Windows use `py -3` or your available Python command. The upgrade backs up replaced files and a SQLite snapshot to the installation's `backups/` directory. The active database stays in place. Restart using the existing launcher and confirm the version with `assistantctl --version`.

## Supported platforms

| Platform | How to run it | Verification |
| --- | --- | --- |
| **macOS** | Python 3.9+, Git, and a modern browser. Run the CLI or open `打开个人助理.command`. | Fresh installs, paths with spaces and Chinese characters, single and multiple project setups, reinitialization, and all five pages have been tested. |
| **Windows** | Python 3.9+, Git for Windows, and a modern browser. Use PowerShell or open `打开个人助理.cmd`. | The launcher and login-start commands are included. A test on a Windows machine is pending. |
| **Linux** | The Python CLI is available to try. | End-to-end Linux testing is pending. Login-start integration is implemented for macOS and Windows. |

The dashboard uses the Python standard library and SQLite. It listens on `127.0.0.1` by default. Any model access is handled by the agent client.

## Supported agents

| Agent | Installation or access | Conversation import |
| --- | --- | --- |
| **Codex, local** | Copy `personal-assistant/` to `~/.agents/skills/`. Invoke `$personal-assistant`. [Codex Skills docs](https://developers.openai.com/codex/skills) | Reads the supported local Codex history indexes and session logs. |
| **Claude Code, local** | Copy `personal-assistant/` to `~/.claude/skills/`. Invoke `/personal-assistant`. [Claude Code Skills docs](https://code.claude.com/docs/en/skills) | Reads the supported local Claude Code session logs. |
| **Cursor, Gemini CLI, CodeBuddy, and other local agents** | Agents with filesystem and shell access can read the skill or the installed `个人助理/AGENTS.md` and share the same CLI. | Their local skill directories can contribute to the inventory. Native invocation and conversation import are unverified. |
| **Remote or cloud agents** | The execution environment needs access to the same installation directory and its CLI. | Local history is available only when the execution environment can access those files. |

Conversation import is scoped to the selected workspace. Supported local histories include Codex, Claude Code, WorkBuddy, and Antigravity sessions with verified workspace paths. Doubao Work accepts manually prepared JSONL. The dashboard groups each conversation once per day.

## Scan status

The dashboard shows cumulative imports, the last successful scan, and a status message for each source. Git counts commits. Conversation sources count daily conversation records. The lookback includes today, with 0 representing all history. Changing this setting affects future imports and keeps already imported records.

| Source | Import scope |
| --- | --- |
| Git, Codex, Claude Code | On by default for tracked repositories and matching local workspace history. |
| WorkBuddy | Optional. Reads workspace-matched messages in `~/.workbuddy/projects/*/*.jsonl`. |
| Antigravity | Optional. Reads local Desktop, IDE or CLI indexes and JSONL logs when a local working directory can be verified. |
| Doubao Work | Optional manual JSONL import. Put prepared files in `个人助理/imports/doubao/`. [Record format](personal-assistant/assets/app/AGENTS.md#扫描状态与会话清理) |

Clearing conversations removes their imported text, summaries, and links, and pauses the selected sources. The assistant preserves original logs, backups, and manually verified outcomes. Re-enabling a source permits reimport using the current lookback.

## Data and handoff

- The installed dashboard writes to `个人助理/assistant.sqlite3` and refreshes `个人助理/当前状态.md`. A fresh installation in a Git repository adds an ignore file inside the assistant directory.
- The browser and agents use the same database. Run `assistantctl status` to refresh the handoff, `assistantctl show --day YYYY-MM-DD` to inspect a date, and `assistantctl skills` to list local skill entry points. [Full command reference in Chinese](personal-assistant/assets/app/AGENTS.md)
- Project scans read Git history, daily reports, and file metadata. Last modified reflects filesystem changes. Last activity reflects the latest recorded workday for the project.
- Dates use Shanghai time. Weekly reviews first appear at 20:00 on Sundays. Year-end summaries first appear at 20:00 on December 31.
- To move an installation, stop the service and copy the whole `个人助理/` directory, preserving the relative project layout. Running initialization again preserves goals, tasks, and history.

## Repository layout

```text
personal-assistant/
├── SKILL.md       First-run setup and daily agent workflow
└── assets/app/    Local dashboard, CLI, platform launchers, and acceptance tests
```

[View the skill](personal-assistant/SKILL.md) · [Read the full command reference](personal-assistant/assets/app/AGENTS.md)
