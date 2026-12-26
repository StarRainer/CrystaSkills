# CrystaSkills

## Botzone

安装后用 `$botzone` 描述任务，例如「看看我的亚马逊棋 Bot 现在能挑战谁，先别打」。[入口](skills/botzone/SKILL.md)按需选择指南，各脚本也可独立使用。

| 任务 | 指南 |
| --- | --- |
| 登录与核对账号 | [账号会话](skills/botzone/references/auth.md) |
| 看排名、积分、在榜版本和前 N 名 | [排名与积分](skills/botzone/references/ranking.md) |
| 查手动天梯候选和额度、单次计分挑战、上榜退榜与积分 | [天梯管理](skills/botzone/references/ladder.md) |
| 无人值守预检、诊断网络和账号权限 | [天梯预检](skills/botzone/references/doctor.md) |
| 查败局、超时，核验换色战绩 | [对局回放](skills/botzone/references/matches.md) |
| 管理本地 AI 密钥，用本机程序与一个或多个线上 Bot 对战一局 | [本机对战](skills/botzone/references/localai.md) |
| 创建、修改和删除 Bot，发布新版本、核实提交、查设置、版本和源码 | [Bot 管理](skills/botzone/references/bot.md) |
| 查容量、管理目录、上传下载、校验、复制、移动、重命名和删除 | [账号存储](skills/botzone/references/storage.md) |

## 安装与升级

使用 Python 3.9+，运行脚本只需标准库。各项目自行合并源码、编译和测试。创建和更新 Bot 直接使用单个源码文件。模型等资源交给存储模块单独管理。从本仓库根目录执行以下命令。

```sh
python install.py --project ../my-project
```

已安装旧版或有本地改动时，先检查提示的目录，确认后用 `python install.py --project ../my-project --update`。升级把原来的六个入口及共享目录备份至目标项目的 `.agents/backups/bz-…/`，保留其中的本地修改。目标位置已有的同名文件会更新。请将 `.agents/` 留在版本控制之外。

旧版 `history.py` 和 `deploy.py` 合并为 `bot.py`。升级会备份旧命令和对应指南。无需准备发布目录或 `build.json`。升级前若有未核实的旧提交，先核对线上版本，避免重复发布。在目标项目根目录查看帮助。

```sh
python -X utf8 .agents/skills/botzone/scripts/bot.py --help
```

[运行环境与 ID](skills/botzone/references/usage.md)说明了路径、账号和占位符。公开查询走匿名 HTTPS。凭据留在本机，私有代码和模型仅用于获准的目标。发起对战、上传、修改 Bot、发布或切换上榜状态须经明确授权。删除整个 Bot 以及编辑时提交开源勾选（含保留开源）需要先展示预览，再单独确认。[发布流程](skills/botzone/references/bot.md)支持预览、提交、回读和异常恢复。

## 离线验证

```sh
python -m unittest discover -s tests -v
```

可用[常见请求](tests/discovery.md)复查任务路由和多步操作。
