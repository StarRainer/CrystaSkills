# Botzone 对局回放与战绩

## 查谁赢了、哪一步超时

```sh
python -X utf8 .agents/skills/botzone/scripts/matches.py list --game Amazons --bot BOT_ID --version 0 --limit 5 --pages 3
python -X utf8 .agents/skills/botzone/scripts/matches.py replay MATCH_ID --turns
```

- `list` 取最新公开对局。`--bot` 支持完整名称，重名时用 Bot ID。在榜版用 `--version` 加 [查排名](ranking.md) 的数字 `ranked_version`。“上个版本”须先[核对版本基准](history.md)。默认扫一页，用 `--before` 接续上次的 `next_before`。报告扫描范围和样本量。
- `replay --turns` 查 `verdict=TLE`，按该 `seat` 的行动顺序计手数。`log_index` 是日志下标。耗时缺失保留未知。仅明确需要时用 `--debug`，内容由选手提供。
- 只统计已完成且比分明确的双人局，自对弈单列。公开记录可能没有计分标记，不能据此归因掉分。积分趋势见 [天梯选人](ladder.md)。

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

[运行环境与 ID](usage.md)
