# CrystaSkills

## Botzone

安装后用 `$botzone` 描述任务，例如「只看看排在我上一名的对手，先别打」。[入口](skills/botzone/SKILL.md)按需选择指南，六个脚本可以独立使用。

| 任务 | 指南 |
| --- | --- |
| 看排名、积分、在榜版本和前 N 名 | [排名与积分](skills/botzone/references/ranking.md) |
| 挑最高分、上一名、下一名或最低分的对手，记录积分变化 | [天梯选人](skills/botzone/references/ladder.md) |
| 查败局、超时，核验换色战绩 | [对局回放](skills/botzone/references/matches.md) |
| 本机程序与线上 Bot 换色，预览、查进度或续跑 | [本机对战](skills/botzone/references/localai.md) |
| 查线上设置、版本或源码差异 | [版本与源码](skills/botzone/references/history.md) |
| 打包、测试重启、核对发布结果 | [打包与发布](skills/botzone/references/deploy.md) |

## 安装与升级

使用 Python 3.9+，运行脚本只需标准库。编译 Rust 或 C++ 源码另需对应编译器。从本仓库根目录执行以下命令。

```sh
python install.py --project ../CrystaPly
```

已安装旧版或有本地改动时，先检查提示的目录，确认后用 `python install.py --project ../CrystaPly --update`。升级把原来的六个入口及共享目录备份至目标项目的 `.agents/backups/bz-…/`，保留其中的本地修改。目标位置已有的同名文件会更新。请将 `.agents/` 留在版本控制之外。

原来的 `$botzone-…` 调用改用 `$botzone`。脚本参数不变，路径统一为 `.agents/skills/botzone/scripts/`。例如将 `botzone-deploy/scripts/deploy.py` 改为 `botzone/scripts/deploy.py`。在目标项目根目录查看帮助。

```sh
python -X utf8 .agents/skills/botzone/scripts/deploy.py --help
```

[运行环境与 ID](skills/botzone/references/usage.md)说明了路径、账号和占位符。公开查询走匿名 HTTPS。凭据、私有代码和模型只保存在受控的本地目录。发起本机对战或线上发布须经明确授权。天梯脚本只选人和跟踪积分，正式提交通过 Botzone 网页完成。

## 离线验证

```sh
python -m unittest discover -s tests -v
```

可用[常见请求](tests/discovery.md)复查任务路由和多步操作。
