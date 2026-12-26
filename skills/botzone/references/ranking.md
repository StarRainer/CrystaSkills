# Botzone 查排名与积分

`BOT_ID` 已知时直接查单个 Bot。只有名称时，先从指定游戏的榜单或 [版本与源码](history.md) 的账号列表核对作者和 Bot ID。

```sh
python -X utf8 .agents/skills/botzone/scripts/ranking.py --bot-id BOT_ID
python -X utf8 .agents/skills/botzone/scripts/ranking.py 亚马逊棋 --top 10
python -X utf8 .agents/skills/botzone/scripts/ranking.py Amazons --start 26 --top 15
python -X utf8 .agents/skills/botzone/scripts/ranking.py --list
```

- 单个 Bot 看 `ranked`、`rank` 和 `score`。未入榜时名次为空。最新版和在榜版可能不同。查在榜战绩向 [对局回放](matches.md) 的 `list --version` 传 `ranked_version` 数字。[本机对战](localai.md)传 `bot_id`，使用最新提交。`ranked_version_id` 和 `version_id` 分别是在榜版和最新提交的复制 ID。
- 榜单按名次从 1 起算，上例第三行查第 26 至 40 名。`copy_id` 对应这行的在榜版本。报告游戏、查询时间、名次和实际返回数量。找前百开源选手用 `--top 100`，取 `open_source=true` 的条目。空值保留未知。
- 选上一名、跟踪积分用 [天梯选人](ladder.md)。查某一局输给谁用 [对局回放](matches.md)。

公开查询无需登录。[运行环境与 ID](usage.md)
