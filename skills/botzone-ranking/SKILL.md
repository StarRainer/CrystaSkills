---
name: botzone-ranking
description: "查 Botzone 当前排名、积分、是否加入天梯，或按名次列出一段榜单及开源状态。"
---

# Botzone 查排名与积分

`BOT_ID` 已知时直接查单个 Bot。只有名称时，先从指定游戏的榜单或 $botzone-history 的账号列表核对作者和 Bot ID。

```sh
python -X utf8 .agents/skills/botzone-ranking/scripts/ranking.py --bot-id BOT_ID
python -X utf8 .agents/skills/botzone-ranking/scripts/ranking.py 亚马逊棋 --top 10
python -X utf8 .agents/skills/botzone-ranking/scripts/ranking.py Amazons --start 26 --top 15
python -X utf8 .agents/skills/botzone-ranking/scripts/ranking.py --list
```

- 单个 Bot 看 `ranked`、`rank` 和 `score`。未入榜时名次为空。最新版和在榜版可能不同。查在榜战绩向 $botzone-matches 的 `list --version` 传 `ranked_version` 数字。指定本机对战版本用 `ranked_version_id`，最新提交的复制 ID 是 `version_id`。
- 榜单按名次从 1 起算，上例第三行查第 26 至 40 名。`copy_id` 对应这行的在榜版本。报告游戏、查询时间、名次和实际返回数量。找前百开源选手用 `--top 100`，取 `open_source=true` 的条目。空值保留未知。
- 选上一名、跟踪积分用 $botzone-ladder。查某一局输给谁用 $botzone-matches。

公开查询无需登录。[运行环境与 ID](../_botzone/usage.md)
