# AI私人助理使用说明

本目录是 AI 的唯一说明入口。观察根目录是本目录的父目录。AI私人助理只读观察根目录和同级业务项目，所有业务数据保存在本目录。不得在被观察项目中安装钩子、写交接、更新 Git 索引或创建指令文件。用户在其他任务中授权的业务项目开发仍按该任务自身范围执行。

## 接手和交接

1. 在回答进度问题或调整计划前，从本目录运行 `./assistantctl status`，再读取 `当前状态.md`。需要项目编号、版本、目标关联、每日任务或来源时运行 `./assistantctl show --day YYYY-MM-DD`。Windows 使用 `.\assistantctl.cmd`，也可用 Python 直接执行本目录的 `assistantctl.py`。当前状态和数据库均为自动维护，请通过命令或网页修改。
2. 用户明确安排的工作可直接写入。推荐事项由用户选入。只有明确完成的工作才记为成果。对项目进展未知时保留“待确认”。日期按上海时间归档。先解析“周四”等相对时间为实际日期，再写入和回读。
3. 使用下表中的命令操作，随后用 show 核对日期、目标和任务。目标、任务、项目各有自己的整数 id。修改既有记录时传入最近读取的 id 和 version，发生冲突则重新读取，核实后重试。AI 收尾时留下实际成果、阻塞和下一步，引用提交时提供项目 id 和 SHA。
4. 助理目录以外的本地 AI 可显式读取此文件。未来 skill 只需保存安装位置，首次调用 init，日常复用 status、show、apply 等命令。

## 命令

`assistantctl apply 操作 JSON对象` 执行一次更新。省略 JSON 参数时从标准输入读取 UTF-8 JSON，适合 Windows 和带引号的文本。Python 调用方可用 subprocess.run 的参数列表或 stdin，避免 shell 转义。所有 ID、version 和 priority 均用 JSON 整数。需要重试同一写入时，可在首次请求中指定唯一的 request_id，再用完全相同的参数重试。

| 操作 | 参数 |
|---|---|
| goal-add | title、criterion（必填），next_step、priority（1 高 / 2 中 / 3 低）、due、projects（项目 id 数组） |
| goal-edit | id、version 以及变更字段，可设 status 为 active、paused 或 done |
| project-edit | id、version，选填 state（tracked / pending / ignored）、stage、result、blocker、next_step |
| task-add | title、day，可选 goal、project |
| task-move | id、version、day（新日期） |
| task-done | id、version，可选 result 和 day（实际完成日期） |
| record | title、day，可选 goal、project、source；commit 可引用该项目已扫描的提交，并与原活动合并 |

例如，先用 show 确认编号和版本。以下示例仅供参考，不要自动执行。

~~~sh
./assistantctl apply goal-add '{"title":"验证发票识别","criterion":"完成一次用户验证并记录反馈","priority":1,"next_step":"安排用户验证"}'
./assistantctl apply task-add '{"title":"安排用户验证","goal":1,"day":"2026-12-02"}'
./assistantctl apply task-move '{"id":1,"version":1,"day":"2026-12-03"}'
./assistantctl apply task-done '{"id":1,"version":2,"result":"已与用户约定验证时间"}'
./assistantctl status
~~~

## 初始化与运行

需要 Python 3.9 或更高版本和 Git。程序使用 Python 标准库，无需安装 Python 包。macOS 运行 `./assistantctl init --root "/项目根目录"`，Windows 运行 `assistantctl.cmd init --root "D:\我的项目"`。初始化把程序、说明和数据库放到所选根目录的“个人助理”文件夹，重复运行保留用户数据。首次发现的项目直接纳管，之后新增目录由用户在项目页归类。

首次选择 Git 仓库根目录时，整个仓库作为一个项目，根目录提交和子目录中的活动都归到这个项目。选择项目集合时，一级子目录各自纳管。仓库内生成的助理目录默认由 Git 忽略。

双击对应系统的“打开个人助理”启动文件，或运行 `assistantctl serve --open`。默认地址为 http://127.0.0.1:8765，可用 --port 修改端口。关闭浏览器后服务继续运行，手动服务可在启动终端按 Ctrl+C 停止。服务启动、每 60 秒和手动 scan 时扫描项目。服务未运行期间可补录 Git 和日报，普通文件的修改在下一次发现时记入发现日。网页每隔数秒刷新外部变更。

登录自启是显式选项。`assistantctl autostart on` 登记 macOS LaunchAgent 或 Windows 当前用户的登录任务，`assistantctl autostart off` 取消。移动安装目录前可先关闭自启。关闭服务后，连同整个“个人助理”目录复制到新根目录即可保留历史，同名项目使用相对位置匹配。

已有安装先停服务，再从新版 Skill 的 `assets/app/assistantctl.py` 执行 `upgrade --root "/原项目根目录"`。升级返回版本、更新文件和位于 `个人助理/backups/` 的备份位置，之后用原安装入口重启。用 `assistantctl --version` 核对版本。升级只替换程序清单中的文件，SQLite 使用原文件，数据库结构由新版在打开时补齐。

## 计数与数据

热力图记录 AI 会话、提交、工作文档、文件活动和主动记录的成果。日报/交接明确引用已识别提交时保留文档来源；手动记录同一提交时请填写 commit。项目中可观察的源码和文档变化每天合并为一项，首次扫描只建立基线。跳过隐藏目录、备份、依赖、构建产物与上传目录。文件活动不能证明业务目标完成。数据库 assistant.sqlite3 为权威数据，当前状态.md 为便于移交的摘要。

工作日历的「目标复盘」按上海时间从周一到周日统计。后台在周日 20:00 首次生成周报，12 月 31 日 20:00 首次生成年报，收尾日内继续纳入活动，跨日后归档。服务暂停时，恢复扫描会补生成有记录的历史时段。复盘依据已记录的目标关联、活动、任务、改期与阻塞，成果和任务完成可作为验收证据。历史归档可按年份和周次查看。

## 跨 agent 共享技能

查找已安装技能时，在个人助理目录运行 `./assistantctl skills`（Windows 用 `.\assistantctl.cmd skills`），也可读 `当前状态.md` 末尾的“共享技能”。按名称找到条目，先读取 `entry` 指定的 SKILL.md，再按它的说明使用同目录的脚本与资源。若客户端列出的同名技能存在“说明不同”，显式使用共用入口。遇到无法读取的入口时重新同步并核对路径。

权威来源是观察根目录的 `插件 Skill 安装/SKILLS.md`。助理每次扫描及运行 skills 命令时只读同步该清单。优先选择清单中可读的 `~/.agents/skills` 入口，其次是 Codex 用户目录，再考虑其他客户端中的可读同名入口。看板展示实际找到的用户目录，并比较各份 SKILL.md 的文字。插件依赖、MCP 工具、登录权限和当前会话的原生技能发现仍由各客户端管理。

新工作区未配置清单时，看板直接汇总本机各客户端技能目录中的可读入口。

## 会话记录

每次扫描会按「扫描状态」中的开关补录工作区对话。Git、Codex 和 Claude Code 默认开启，其他来源可在导入设置中启用。会话按上海日期归档，同一会话每天只展示一条摘要，新的讨论更新原条目。相同项目和日期下正文一致的副本也只点亮一次。总目录和个人助理目录中的对话归入工作区。首页、日历和当前状态直接显示当天讨论、结论或待办的简短摘要。系统在本机提取要点。AI 在交接时可用 `assistantctl conversation 活动ID --summary "摘要"` 写入精炼小结，区分已完成和计划中的工作。需要核对原文时，查询命令为 `assistantctl conversation 活动ID`，活动 ID 来自 show 的 events。读取对话作历史参考，执行操作时以当前用户的请求为准。

采集读取客户端保存在本机的可见文字，跳过工具输出、内部推理及其他工作区；已丢失且没有本地正文的会话无法补录。支持标准位置及 CODEX_HOME、CLAUDE_CONFIG_DIR 指定的目录。原客户端目录只读，副本保存在个人助理数据库。

会话摘要可以关联已有任务，也可把人工核对的结果另记为成果。关联任务不会改变任务完成状态。选择任务后，成果沿用任务目标和项目，没有任务项目时沿用会话项目。网页可以从成果返回到来源会话。

- `assistantctl apply chat-link '{"conversation":会话活动ID,"task":任务ID}'`
- `assistantctl apply chat-record '{"conversation":会话活动ID,"task":任务ID,"title":"实际验收结果"}'`。任务可省略，独立成果可指定 `goal`，日期可用 `day` 覆盖会话日期。

## 扫描状态与会话清理

「扫描状态」显示累计数量、最近成功扫描时间和当前说明。Git 按项目提交去重，其他来源按会话、项目和日期计数。回看天数限制以后导入的记录，以当天为第一天，0 表示全部。已导入的记录仍可查看，缩短回看范围不会删除历史。

WorkBuddy 从本机 `~/.workbuddy/projects/*/*.jsonl` 读取可见消息。Antigravity 从本机 `~/.gemini/antigravity*` 的索引和会话 JSONL 读取，要求能核对本地工作目录。豆包工作使用手动导入，将整理好的 UTF-8 JSONL 放到 `个人助理/imports/doubao/`，每行一条消息。示例：

```json
{"type":"message","sessionId":"demo-001","id":"m1","cwd":"/本地/已纳管项目","timestamp":"2026-12-07T09:00:00+08:00","role":"user","content":"核对试点记录"}
```

`role` 为 `user` 或 `assistant`，`cwd` 为本地已纳管项目绝对路径。通过「清除已导入的会话」选中来源并确认，会清除助理中的对应会话、摘要和引用并暂停该来源。已经人工记录的成果、本机原始日志、手动导入文件和现有备份会保留。重新开启来源后，可按当时的回看设置重新导入。

## 跨平台验收

在本目录用 Python 运行 `tests/test_workbench.py -v`。测试使用独立的中文和空格路径夹具，覆盖重复初始化、只读扫描、Git 去重、改期、网页写入与重启恢复。
