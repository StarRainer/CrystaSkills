---
name: botzone-ladder
description: "按最高分、上一名、下一名或最低分选 Botzone 天梯对手，不开局。持续跟踪积分，用已保存的快照比较变化。"
---

# Botzone 选天梯对手与跟踪积分

## 只选对手

沿用用户指定的策略。没指定时问一次四选一。直接查榜，不估算胜率、不先试打。只要一名时返回名次、名称和积分即可。

```sh
python -X utf8 .agents/skills/botzone-ladder/scripts/ladder.py plan BOT_ID --strategy above
```

| 策略 | 选谁 |
| --- | --- |
| `highest` / `lowest` | 从榜首或榜尾找可选对手，默认一名。跳过同账号、禁用或版本不符者。可用 `--limit` 取多名 |
| `above` / `below` | 严格选第 N−1 / N+1 名，同分也按榜单名次。不可选或越界时说明原因，不替换 |

- `plan` 和 `watch` 要求己方在榜版与最新版一致且可用。`--version-id VERSION_ID` 可额外锁定该版。候选也须满足版本条件。达到 `--target` 后停止选人或采样。
- 要保存清单，加 `--out artifacts/plan.json`。确认 `candidates` 非空且用户另要本机测试后，才交给 $botzone-localai。脚本不能发起计分挑战或切换上榜状态。

## 跟踪积分

查当前名次用 $botzone-ranking。查昨晚输给谁或是否超时用 $botzone-matches。没有历史快照时，无法补算昨晚的积分差。

```sh
python -X utf8 .agents/skills/botzone-ladder/scripts/ladder.py watch BOT_ID --out artifacts/watch --samples 3 --interval 300
python -X utf8 .agents/skills/botzone-ladder/scripts/ladder.py watch BOT_ID --out artifacts/watch --resume
python -X utf8 .agents/skills/botzone-ladder/scripts/ladder.py report artifacts/watch
```

- 第一次用新目录，续查追加到同一目录。默认每次采样 1 次，上例首行采 3 次，间隔 300 秒。只查积分加 `--pages 0`。切换版本另建目录，遇到限流暂停。
- 积分差只覆盖首末快照。对局列表可能包含首次采样前或 `--before` 补查的旧局，默认只扫一页。不能用分差判定单局是否计分。
- `report` 离线汇总。按时间和平台记录核实后，每局传一次 `--ranked-id MATCH_ID` 或 `--unranked-id MATCH_ID`。标注只对当次报告有效。自测、未知和未核实局不计天梯胜负。

[运行环境与 ID](../_botzone/usage.md)
