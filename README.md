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
| 查线上设置、版本或源码差异 | [版本与源码](skills/botzone/references/history.md) |
| 查容量、管理目录、上传下载、校验、复制、移动、重命名和删除 | [账号存储](skills/botzone/references/storage.md) |
| 登记项目成品、新建与更新版本、核对发布结果 | [成品登记与发布](skills/botzone/references/deploy.md) |

## 安装与升级

使用 Python 3.9+，运行脚本只需标准库。各项目自行合并源码、编译和测试。发布入口接收现成的单文件或带 `build.json` 的目录。从本仓库根目录执行以下命令。

```sh
python install.py --project ../my-project
```

已安装旧版或有本地改动时，先检查提示的目录，确认后用 `python install.py --project ../my-project --update`。升级把原来的六个入口及共享目录备份至目标项目的 `.agents/backups/bz-…/`，保留其中的本地修改。目标位置已有的同名文件会更新。请将 `.agents/` 留在版本控制之外。

原来的 `$botzone-…` 调用改用 `$botzone`。发布时将原构建参数换成 [`--bundle` 或 `--source`](skills/botzone/references/deploy.md)，路径统一为 `.agents/skills/botzone/scripts/`。例如将 `botzone-deploy/scripts/deploy.py` 改为 `botzone/scripts/deploy.py`。在目标项目根目录查看帮助。

```sh
python -X utf8 .agents/skills/botzone/scripts/deploy.py --help
```

[运行环境与 ID](skills/botzone/references/usage.md)说明了路径、账号和占位符。公开查询走匿名 HTTPS。凭据留在本机，私有代码和模型仅用于获准的目标。发起对战、上传、发布或切换上榜状态须经明确授权。[发布流程](skills/botzone/references/publish.md)支持预览、提交、回读和异常恢复。

## 离线验证

```sh
python -m unittest discover -s tests -v
```

可用[常见请求](tests/discovery.md)复查任务路由和多步操作。
