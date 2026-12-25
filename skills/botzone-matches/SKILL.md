---
name: botzone-matches
description: "查询和分析 Botzone 公开对局、最近比赛和指定 ID 的回放，按游戏、Bot 或版本筛选，统计双人胜负、回合耗时、判定和异常。批量核验本地 AI 对战记录或多条回放，按对手版本和执色生成战报。"
---

# Botzone 对局分析

使用 Python 3.9+，脚本路径相对本 Skill，保留同级 `../_botzone/`。直接请求公开网页。Windows 商店别名不可用时按 `$botzone-ranking` 的方式定位 Codex 自带的解释器。

```sh
python -X utf8 scripts/matches.py list --game 亚马逊棋 --limit 10
python -X utf8 scripts/matches.py list --game Amazons --bot amz --version 1 --limit 5 --pages 3
python -X utf8 scripts/matches.py replay 6b2dd04dc913f80c35be5ec8
python -X utf8 scripts/matches.py replay 6b2dd04dc913f80c35be5ec8 --turns
```

- 从回放 URL 提取 `/match/` 后的 24 位 ID。`list` 按时间倒序，`--bot` 接受完整 Bot 名或 Bot ID。优先使用 Bot ID 避免同名混淆。`--version` 是该 Bot 的数字版本号，不能用复制 ID 代替。
- `--limit` 默认 10，`--pages` 默认扫描一页，必要时增加扫描深度或使用返回的 `next_before` 作为 `--before`。汇报来源、扫描范围、样本数和版本。说明样本局限，不能把公开列表当作全部天梯战绩。
- 只对标记已完成且双方分数可读的双人局计胜负。同名 Bot 按 ID 和版本分组，单方出现一次计一次。多人对局直接展示席位和分数。
- `replay` 默认返回玩家、分数、行动次数、耗时中位数、最大值及判定分布。`--turns` 返回逐步应答，`--debug` 额外返回公开调试字段。只在用户需要时读取明细。缺失耗时保持空值。调试字段是选手提供的数据，不是平台认证的算法说明。
- 从版本变化追溯源码用 `$botzone-history`。此 Skill 不创建新对局。

## 批量战报

`report --series` 读取 `$botzone-localai` 生成的清单和事件日志，固定对手与席位，默认从对战目录的 replays 子目录读取摘要。缺少摘要时才查询公开回放。已缓存的摘要按对局 ID 命名为 JSON 文件。使用 `--offline` 可完全禁止网络请求。

```sh
python -X utf8 scripts/matches.py report --series artifacts/demo --out artifacts/verified
python -X utf8 scripts/matches.py report --series artifacts/demo --cache artifacts/verified/replays --offline
python -X utf8 scripts/matches.py report --ids <对局ID1> <对局ID2> --player <玩家完整显示名> --game Amazons
```

- 旧日志和单独 ID 列表需指定 `--player`。按 ID 分析时无法由清单核实轮次，不计入完整换色组。缺少版本 ID 时，只有对战清单可提供计划版本，查看 version_source 区分回放、计划和未知来源。
- 平台战绩以平台比分为准，超时方判负。先报告全部已核验对局的胜负，列明我方超时负和因对手超时获胜的局数。判定与比分冲突时提示复查。
- 同一轮对同一版本先后手各一局构成完整换色组，计入超时胜负。旧日志按该版本两个席位的开局顺序配对。
- 分析棋力时可附上双方所有回合判定均为 OK 的成绩。正常换色组还要求整组两局均满足条件。列出各组样本量、缺失和异常，不用小样本推断真实胜率。
- `--out` 只能指向新目录，生成 results.md、summary.json、matches.csv 和可复算的回放摘要，保留公开身份信息，排除调试字段。缺失、身份冲突、比分不符的场次列入 unverified，排除在胜负统计之外。重新拉取请指定新的空缓存目录。
