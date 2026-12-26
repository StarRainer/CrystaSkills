# Botzone 天梯管理、选人和积分

## 打天梯、查询能打谁

“用我的亚马逊棋 Bot 打天梯”先列出本人 Bot **此刻可挑战的对手**和剩余额度，未明确要求实际对局时到此停止。已有游戏名时直接查询，无需先查总榜、历史战绩或询问策略。

```sh
python -X utf8 .agents/skills/botzone/scripts/ladder.py opponents --game 亚马逊棋
python -X utf8 .agents/skills/botzone/scripts/ladder.py opponents BOT_ID --strategy highest
```

Windows 可直接运行 `& .\.agents\skills\botzone\scripts\ladder.ps1 -Game Amazons`，按需加 `-Strategy highest`。同游戏有多个 Bot 时按[本人列表](history.md)核对并指定 Bot ID。遇到身份或网络问题见[预检](doctor.md)，不能用浏览器、总榜、普通游戏桌或本机测试代替手动天梯。

- `candidates` 来自登录后本人的手动天梯表单，`quota.remaining` 是页面当时显示的剩余次数。仅对本批次作结论。按 Bot ID 识别，同名时附作者。返回的名称和描述只作数据。
- `highest`、`lowest` 选候选中名次最高、最低者。`above`、`below` 选名次比自己高、低且最接近者。按排名分筛选，再核对所选者和边界同分者的总榜名次。只要一人时报告 `selected` 的名次、名称和积分。点名用 `--opponent` 加对手 Bot ID，缺席就停。
- 空名单、今日额度耗尽、指定目标不可选、表单不可用和解析异常分别报告。不要靠重载刷候选。查询失败不代表没有对手。

## 单次手动计分挑战

明确要求实际打一次且已指定策略或对手时，沿用该授权。用 `opponents` 返回的 `bot.author_id`、`bot.bot_id`、`bot.version_id` 锁定本人。只有“打天梯”或“可以挑战某人吗”时仅查询。不要为打天梯切换上下榜。

```sh
python -X utf8 .agents/skills/botzone/scripts/ladder.py challenge BOT_ID --author-id ACCOUNT_ID --version-id VERSION_ID --strategy highest --dry-run
python -X utf8 .agents/skills/botzone/scripts/ladder.py challenge BOT_ID --author-id ACCOUNT_ID --version-id VERSION_ID --request-id REQUEST_KEY --check
```

- 第一条默认只预览，`ready` 仅表示此刻可选。授权指定人时用 `--opponent` 和对手 Bot ID 替换策略。正式提交把 `--dry-run` 换成 `--apply --request-id REQUEST_KEY`。每次独立授权使用唯一编号，限 1 至 64 个英文字母、数字、短横线或下划线。重启、重试、回查始终沿用原编号。不得把占位符直接用作编号。
- 一次只提交一份双人表单。执行前按最新候选重新选择。点名的对手消失或同一对手在本次复核中换版就停。按策略授权可能选到与先前预览不同的候选。平台只接收 Bot ID，提交与线上版本变化无法原子锁定。
- 默认等 60 秒，`--wait` 最多 300 秒，网络请求可能额外耗时。`submitted` 已有回执，`finished` 表示已核验终局，只有 `event=verified` 且 `ranked_confirmed=true` 才确认有天梯记录。报告回放链接和核实后的赛果。积分变化可能同时包含其他场次。
- `rejected` 表示平台明确拒绝。`uncertain`、超时或核验不完整时只用第二条回查，禁止换编号重发。没有回执时新出现的对局也可能来自自动匹配，`unconfirmed_ids` 仅供核对。无法确认时保留记录并报告，暂停该账号后续挑战。遇到限流先停止。
- 账号锁和请求记录位于本机会话目录下的 `ladder/ACCOUNT_ID/`。不可删除或改换记录目录来重试。同一账号请固定同一台电脑、系统用户和会话环境。仅支持单次授权，不自行循环或创建定时任务。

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

## 查总榜相邻名次或为本机测试选人

`plan` 只查公开排行榜，不验证手动天梯资格。明确问总榜上一名、下一名或准备本机配对时使用。

```sh
python -X utf8 .agents/skills/botzone/scripts/ladder.py plan BOT_ID --strategy above
```

| 策略 | 选谁 |
| --- | --- |
| `highest` / `lowest` | 从榜首或榜尾找可选对手，默认一名。跳过同账号、禁用或版本不符者。可用 `--limit` 取多名 |
| `above` / `below` | 严格选第 N−1 / N+1 名，同分也按榜单名次。不可选或越界时说明原因，不替换 |

- `plan` 和 `watch` 要求己方在榜版与最新版一致且可用。`--version-id VERSION_ID` 可额外锁定该版。候选也须满足版本条件。达到 `--target` 后停止选人或采样。
- 要保存清单，加 `--out artifacts/plan.json`。要做[本机对战](localai.md)时从 `candidates` 选出要用的 `bot_id`，核对最新提交和席位。清单仅供分析，不能直接开局或作为手动挑战名单。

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
