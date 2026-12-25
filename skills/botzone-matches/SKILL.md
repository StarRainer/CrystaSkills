---
name: botzone-matches
description: "查询和分析 Botzone 公开对局、最近比赛和指定 ID 的回放，按游戏、Bot 或版本筛选，统计双人胜负、回合耗时、判定和异常。"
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
