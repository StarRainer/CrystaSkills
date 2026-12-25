# Botzone 天梯管理、选人和积分

## 参加、退出与核实版本

先分清用户要参加天梯、选对手，还是做[本机测试](localai.md)。参加后由平台安排天梯对局。只查当前参赛状态、名次与积分可用[查排名](ranking.md)，也可用下面第一条命令。核对某次发版是否已上榜用第二条，填版本回执中的复制 ID。

```sh
python -X utf8 .agents/skills/botzone/scripts/ladder.py status BOT_ID
python -X utf8 .agents/skills/botzone/scripts/ladder.py verify BOT_ID --version-id VERSION_ID
```

`ranked` 是 Bot 参赛状态，`on_ladder` 表示该复制 ID 正在榜上。`version_id` 是最新版本，`ranked_version_id` 是在榜版本。参加或退出均须传最新版的复制 ID。若已在榜，要求在榜版与最新版一致。两版不同时脚本停止切换，报告两个 ID 并核实用户意图，切勿猜测要操作的版本。

用[本机会话](auth.md)确认目标作者，只预览用户要求的方向。`join` 参加，`leave` 退出。

```sh
python -X utf8 .agents/skills/botzone/scripts/ladder.py join BOT_ID --author-id ACCOUNT_ID --version-id VERSION_ID --dry-run
python -X utf8 .agents/skills/botzone/scripts/ladder.py leave BOT_ID --author-id ACCOUNT_ID --version-id VERSION_ID --dry-run
```

- `change_required=false` 时已达目标，停止即可。同游戏另有本人 Bot 在榜时不会自动替换。单独的发版授权不包括退榜、换榜或参加天梯。
- 平台共用一个切换按钮，可能清零积分。只有用户已授权此次切换且接受积分风险，才把对应命令中的 `--dry-run` 换成 `--apply --accept-score-reset`。不要并发操作同一账号。脚本在切换前后检查状态。若响应超时或读回冲突，先用 `verify` 核实，不自动重试。退出后看 `ranked=false`。

## 最近天梯对局

```sh
python -X utf8 .agents/skills/botzone/scripts/ladder.py history BOT_ID --author-id ACCOUNT_ID
```

返回本人 Bot 管理页最近天梯对局的 `match_ids`，条数由平台决定。只覆盖表中记录，不能用缺席证明某局未计分。用[对局回放](matches.md)核对版本和赛果，确认属于报告区间再给 `report` 传 `--ranked-id`。

## 只选对手

沿用用户指定的策略。没指定时问一次四选一。直接查榜，不估算胜率、不先试打。只要一名时返回名次、名称和积分即可。

```sh
python -X utf8 .agents/skills/botzone/scripts/ladder.py plan BOT_ID --strategy above
```

| 策略 | 选谁 |
| --- | --- |
| `highest` / `lowest` | 从榜首或榜尾找可选对手，默认一名。跳过同账号、禁用或版本不符者。可用 `--limit` 取多名 |
| `above` / `below` | 严格选第 N−1 / N+1 名，同分也按榜单名次。不可选或越界时说明原因，不替换 |

- `plan` 和 `watch` 要求己方在榜版与最新版一致且可用。`--version-id VERSION_ID` 可额外锁定该版。候选也须满足版本条件。达到 `--target` 后停止选人或采样。
- 要保存清单，加 `--out artifacts/plan.json`。确认 `candidates` 非空且用户另要本机测试后，才交给 [本机对战](localai.md)。选人不会切换上榜状态，无法指定对手发起计分挑战。

## 跟踪积分

查当前名次用 [查排名](ranking.md)。查昨晚输给谁或是否超时用 [对局回放](matches.md)。没有历史快照时，无法补算昨晚的积分差。

```sh
python -X utf8 .agents/skills/botzone/scripts/ladder.py watch BOT_ID --out artifacts/watch --samples 3 --interval 300
python -X utf8 .agents/skills/botzone/scripts/ladder.py watch BOT_ID --out artifacts/watch --resume
python -X utf8 .agents/skills/botzone/scripts/ladder.py report artifacts/watch
```

- 第一次用新目录，续查追加到同一目录。默认每次采样 1 次，上例首行采 3 次，间隔 300 秒。只查积分加 `--pages 0`。切换版本另建目录，遇到限流暂停。
- 积分差只覆盖首末快照。对局列表可能包含首次采样前或 `--before` 补查的旧局，默认只扫一页。不能用分差判定单局是否计分。
- `report` 离线汇总。按时间和平台记录核实后，每局传一次 `--ranked-id MATCH_ID` 或 `--unranked-id MATCH_ID`。标注只对当次报告有效。自测、未知和未核实局不计天梯胜负。

[运行环境与 ID](usage.md)
