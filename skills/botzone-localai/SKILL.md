---
name: botzone-localai
description: "让本机程序与 Botzone 线上 Bot 换色对战。预览配对、中断后查已打场次，按授权开局或续跑。"
---

# Botzone 本机对战与进度

只查赛果用 $botzone-matches。两名线上 Bot 自测用普通游戏桌。[本地 AI 接口](https://wiki.botzone.org.cn/index.php?title=%E6%9C%AC%E5%9C%B0AI)要求一方是本机。

## 预览配对

选可信的单次应答引擎。`run --dry-run` 只查公开资料并写新目录，省略 `--dry-run` 会实际开局。每轮与每名对手各先手一局。本机测试不计线上 Bot 天梯分。

```sh
python -X utf8 .agents/skills/botzone-localai/scripts/localai.py run --game Amazons --account ACCOUNT_ID --engine ./bot.exe --top 5 --pairs 1 --out artifacts/top5 --dry-run
python -X utf8 .agents/skills/botzone-localai/scripts/localai.py status artifacts/top5
```

- `--top 5` 按榜单版本预览 10 局。指定单个对手改用 `--opponent BOT_ID`，默认最新提交。要打在榜版，另加 `--version VERSION_ID`，填 `ranked_version_id`。
- 已有 $botzone-ladder 选出的清单时，`--ladder-plan` 必须配合 `--dry-run`。下面假定清单只有一名对手，计划共 2 局。

```sh
python -X utf8 .agents/skills/botzone-localai/scripts/localai.py run --game Amazons --account ACCOUNT_ID --engine ./bot.exe --ladder-plan artifacts/plan.json --pairs 1 --out artifacts/paired --dry-run
python -X utf8 .agents/skills/botzone-localai/scripts/localai.py status artifacts/paired
```

## 中断后查打完了哪些局

- 只问进度，对原目录执行 `status` 即止。它只读本地日志。`finished` 含中止局，`planned − finished` 是尚未记终局的场次。`remaining` 只数未登记 ID 的场次。`active` 在平台可能已结束。
- 要逐局明细，从 `events.jsonl` 的 `finished` 事件读取 `mid`，单列 `result=aborted`。要核实平台赛果，用 $botzone-matches 的 `report --series` 查原目录。`uncertain=true` 时可能漏掉尚未登记 ID 的对局，先按[恢复指南](references/recovery.md)核对，查进度无需续跑。

## 已授权才启动或续跑

`resume` 可实际开局。对照原目录的 `lineup.json` 和 `status` 核对账号、引擎、对手版本和局数，保持模型与配置不变。下例只继续 `artifacts/paired` 的两局计划。范围不符时停止。

```sh
python -X utf8 .agents/skills/botzone-localai/scripts/localai.py resume artifacts/paired --account ACCOUNT_ID --engine ./bot.exe
```

如需暂停，在另一个终端执行 `stop artifacts/paired`，当前局结束后停止。密钥只用本地 `BOTZONE_LOCALAI_KEY` 或终端隐藏输入。[协议、凭据与异常恢复](references/recovery.md) · [运行环境与 ID](../_botzone/usage.md)
