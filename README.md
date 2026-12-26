# CrystaSkills

## Botzone 快速开始

支持 Linux、macOS 和 Windows，使用 Python 3.12+，运行脚本只用标准库。Linux 和 macOS 上先检查 `python3 --version`，安装和运行时都用同一个解释器。Windows 可以把下例的 `python3` 换成 `py -3.12` 或符合版本要求的 `python`。

先确认目标项目目录已存在。从仓库根目录安装，把 `../my-project` 换成项目路径，含空格时加引号，例如 `"$HOME/棋类 项目"`。查看帮助无需联网，列游戏时只查询公开数据。

```sh
python3 -X utf8 install.py --project ../my-project
cd ../my-project
python3 -X utf8 .agents/skills/botzone/scripts/bot.py --help
python3 -X utf8 .agents/skills/botzone/scripts/game.py list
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

发起挑战必须指定 `TARGET`，可填 `highest`、`lowest`、`above`、`below` 或对手 Bot ID。交互时未指定且未授权代选，助手会先问你。使用外部调度工具时，把目标和授权写入[定时任务指令](skills/botzone/references/ladder.md#创建和运行定时任务)。例如每天挑战可选对手中排名最高的选手，保存 `highest`，每次按最新名单选人。任务缺少目标时会跳过并报告。

## 重新安装

在 CrystaSkills 仓库根目录运行。重复安装相同内容不会改写文件。若安装目录与当前版本不同，先检查本地改动和待确认操作。

```sh
python3 -X utf8 install.py --project ../my-project --update
```

`--update` 用当前版本替换整个 `.agents/skills/botzone/`。原目录连同本地修改一起保存在 `.agents/backups/bz-…/botzone/`，其他 Skill 目录不受影响。请将 `.agents/` 留在版本控制之外。

如果安装中断且文件占用阻止自动恢复，请解除占用，按安装器打印的路径找回原目录。遇到无法识别的待确认记录时，保留记录并[人工核实原操作](skills/botzone/references/troubleshooting.md)，不要重新提交。

## 离线验证

```sh
python3 -m unittest discover -s tests -v
```

CI 在 Linux、macOS 和 Windows 上分别运行 Ruff、完整离线测试、全新安装和命令检查。三个系统全部通过后，`Skills (Python 3.12)` 才通过。

可用[常见请求](tests/discovery.md)复查任务路由和多步操作。
