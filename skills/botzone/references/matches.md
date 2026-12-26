# Botzone 对局回放与战绩

## 查谁赢了、哪一步超时

```sh
python -X utf8 .agents/skills/botzone/scripts/matches.py list --game Amazons --bot BOT_ID --version 0 --limit 5 --pages 3
python -X utf8 .agents/skills/botzone/scripts/matches.py replay MATCH_ID --turns
```

- `list` 取最新公开对局。`--bot` 支持完整名称，重名时用 Bot ID。在榜版用 `--version` 加 [天梯](ladder.md) 中 `status` 的数字 `ranked_version`。“上个版本”须先[核对版本基准](bot.md)。默认扫一页，用 `--before` 接续上次的 `next_before`。报告扫描范围和样本量。
- `replay --turns` 查 `verdict=TLE`，按该 `seat` 的行动顺序计手数。`log_index` 是日志下标。耗时缺失保留未知。仅明确需要时用 `--debug`，内容由选手提供。
- 只统计已完成且比分明确的双人局，自对弈单列。公开记录可能没有计分标记，不能据此归因掉分。当前名次和积分见 [天梯](ladder.md)。

## 汇总已结束的对局

[本机单局对战](localai.md)显示对局 ID，用 `replay` 查详情。`report --series` 仍可核实旧版留存的换色目录。

```sh
python -X utf8 .agents/skills/botzone/scripts/matches.py report --series artifacts/paired --out artifacts/verified
python -X utf8 .agents/skills/botzone/scripts/matches.py report --series artifacts/paired --cache artifacts/verified/replays --offline
python -X utf8 .agents/skills/botzone/scripts/matches.py report --ids MATCH_ID MATCH_ID_2 --player "[作者]Bot名" --game Amazons
```

- `--series` 核验所有已登记 ID，含本地尚未记终局的场次。`requested` 为登记数，已核验看 `matches`，未通过看 `unverified`。旧日志缺账号时加 `--player`。
- 默认优先读缓存，缺失才联网，`--offline` 只用缓存。`--out` 需新目录，保存 Markdown、JSON、CSV 和回放摘要。逐手数据另查 `replay`。旧缓存可能缺少身份异常标记，存疑时指定全新 `--cache` 目录重新核验。
- **按 ID 报告时，`--game` 只标注游戏和席位，不验证游戏或版本。** 先用 `list` 和 `replay` 核实每局游戏、Bot ID 和数字版本，再用回放里的完整显示名填 `--player`。混合或缺少版本证据时不报指定版本胜率。
- 胜负按平台比分，超时与比分冲突查 `timeout_conflicts`。仅 `--series` 可自动配对，同一轮对同一版本各先手一局才算完整组。`version_source` 区分回放、计划或未知。

## 离线汇总已有天梯记录

```sh
python -X utf8 .agents/skills/botzone/scripts/matches.py report --ladder artifacts/watch
python -X utf8 .agents/skills/botzone/scripts/matches.py report --ladder artifacts/watch --ranked-id MATCH_ID --unranked-id MATCH_ID_2
```

- 指定旧版保存的 `ladder.jsonl` 所在目录。只读本地文件，直接输出报告，不采样、不联网、不改写记录。不能与其他来源、`--player`、`--game`、`--cache` 或 `--out` 混用。
- `score_delta` 和 `places_gained` 只比较首末快照。文件可能含窗口外的对局。缺少历史快照时无法补算过去的分差，不能用分差推断某一局是否计分。
- 按时间和[本人最近天梯记录](ladder.md)核实后，每局传一次 `--ranked-id` 或 `--unranked-id`。标注只对当次报告有效。自测、未知和未核实局不计入天梯胜负。

[运行环境与 ID](usage.md)
