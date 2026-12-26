# CrystaSkills

## Botzone 快速开始

需要 Python 3.9+，运行脚本只用标准库。从本仓库根目录安装到目标项目，进入该项目后即可匿名查游戏列表、查看命令帮助。把 `../my-project` 换成你的项目路径。

```sh
python install.py --project ../my-project
cd ../my-project
python -X utf8 .agents/skills/botzone/scripts/game.py list
python -X utf8 .agents/skills/botzone/scripts/bot.py --help
```

安装后用 `$botzone` 描述任务，例如「看看我的亚马逊棋 Bot 现在能挑战谁，先别打」。[入口](skills/botzone/SKILL.md)按需选择指南，各脚本也可独立使用。

| 任务 | 指南 |
| --- | --- |
| 上传资源、替换 Bot、发版后上榜 | [发布与替换流程](skills/botzone/references/workflows.md) |
| 提交中断、运行设置未生效、待确认操作 | [异常恢复](skills/botzone/references/troubleshooting.md) |
| 登录与核对账号 | [账号会话](skills/botzone/references/auth.md) |
| 查个人主页，修改本人昵称和头像 | [个人资料](skills/botzone/references/profile.md) |
| 查游戏列表、玩家人数、规则、交互协议、样例程序和裁判代码 | [游戏资料](skills/botzone/references/game.md) |
| 查总榜与在榜版本、查可挑战名单和额度、单次或定时计分挑战、上榜退榜与最近天梯对局 | [天梯管理](skills/botzone/references/ladder.md) |
| 查公开对局、复盘逐手操作与超时、下载一局或多局 JSON | [对局数据](skills/botzone/references/matches.md) |
| 管理本地 AI 密钥，用本机程序与一个或多个线上 Bot 对战一局 | [本机对战](skills/botzone/references/localai.md) |
| 创建、修改和删除 Bot，发布新版本、核实提交、查设置、版本和源码 | [Bot 管理](skills/botzone/references/bot.md) |
| 查容量、管理目录、上传下载、校验、复制、移动、重命名和删除 | [账号存储](skills/botzone/references/storage.md) |

### 执行前要核对什么

[运行环境与 ID](skills/botzone/references/usage.md)介绍脚本路径和账号。公开查询使用匿名 HTTPS。凭据只留在本机。源码合并、编译和本地测试由各项目负责。发布只接收单文件源码，模型等资源单独上传。

Bot、存储、个人资料和天梯的写操作先预览。核对账号和目标，获准后在同一终端或任务中给原命令加 `--apply ACCOUNT_ID`。删除整个 Bot、递归删除、公开源码和积分清零风险按各指南单独确认。本机对战的 `play` 会直接开局，只能在授权后执行。已提交但结果不明时，先[核实原操作](skills/botzone/references/troubleshooting.md)。

发起挑战必须指定 `TARGET`，可填 `highest`、`lowest`、`above`、`below` 或对手 Bot ID。交互时未指定且未授权代选，助手会先问你。使用外部调度工具时，把目标和授权写入[定时任务指令](skills/botzone/references/ladder.md#创建和运行定时任务)。例如每天挑战可选对手中排名最高的选手，保存 `highest`，每次按最新名单选人。旧任务缺少目标时会跳过并报告。

## 升级与旧命令迁移

在本仓库根目录操作。已安装旧版或有本地改动时，先检查提示的目录，确认后用 `python install.py --project ../my-project --update`。升级会把早期分拆的 Skill 目录、已移除的命令和指南备份至目标项目的 `.agents/backups/bz-…/`。仍在使用的同名文件将被覆盖，如有本地修改请先自行备份。请将 `.agents/` 留在版本控制之外。

升级过程中按 Ctrl+C 时，安装器会尝试恢复旧文件。如果文件被占用导致回滚失败，按错误提示找到 `.agents/bz-recovery-…/`。解除占用后，按目录中的相对路径把旧文件恢复到 `.agents/` 下，再核对安装。

旧版 `history.py` 和 `deploy.py` 合并为 `bot.py`。升级会备份旧命令和对应指南。无需准备发布目录或 `build.json`。升级前若有未核实的旧提交，先核对线上版本，避免重复发布。

查榜和挑战前的检查已并入 `ladder.py`。升级后不再安装 `ranking.py`、`doctor.py` 或 Windows 启动器 `ladder.ps1`。请同步更新旧命令或任务。

| 原用法 | 现在怎么用 |
| --- | --- |
| `ranking.py --list` | 查游戏列表用 `game.py list`。查游戏资料可填中文名、英文名或游戏 ID。`bot.py check` 和 `create` 要填创建表单中的游戏名 |
| `ranking.py Amazons --start 26 --top 15` | `ladder.py board Amazons 26 40` |
| `ranking.py --bot-id BOT_ID`、`ladder.py verify BOT_ID --version-id VERSION_ID` | `ladder.py status BOT_ID`，查看最新版是否在榜用 `latest_on_ladder` |
| `doctor.py BOT_ID` | 挑战预览自动检查会话、参赛版本、待核实记录与资格 |
| `opponents BOT_ID --strategy highest` | `ladder.py opponents BOT_ID highest`，点名时把策略换成对手 ID |
| 参加、退出或挑战需手填账号、版本与请求编号 | `join BOT_ID`、`leave BOT_ID` 或 `challenge BOT_ID TARGET` 先预览。执行用 `--apply ACCOUNT_ID`，上下榜另需 `--accept-score-reset` |
| `challenge` 按请求编号回查 | `ladder.py challenge BOT_ID --reconcile`，使用原账号和本机记录 |
| `ladder.py plan` | 查总榜相邻名次用 `status` 和 `board`，查实际可挑战名单用 `opponents`。取消自动选人清单导出 |
| `ladder.py watch`、`ladder.py report 目录` | 停止采样，旧记录留给原项目分析 |
| `matches.py list --game Amazons --limit 100` | `matches.py list game Amazons 100`，自动翻页 |
| `matches.py list --bot BOT_ID --version 0` | `matches.py list bot BOT_ID --version 0`，只接受 Bot ID |
| `matches.py replay MATCH_ID --turns --debug` | `matches.py detail MATCH_ID` 返回完整公开日志 |
| `matches.py report` | 已移除。统计由助手完成，保存原始数据用 `matches.py download 本地目录 对局ID…` |

## 离线验证

```sh
python -m unittest discover -s tests -v
```

可用[常见请求](tests/discovery.md)复查任务路由和多步操作。
