# Botzone 本机对战与进度

只查赛果用 [对局回放](matches.md)。两名线上 Bot 自测用普通游戏桌。[本地 AI 接口](https://wiki.botzone.org.cn/index.php?title=%E6%9C%AC%E5%9C%B0AI)要求一方是本机。

## 预览配对

选可信的单次应答引擎。`run --dry-run` 只查公开资料并写新目录，省略 `--dry-run` 会实际开局。每轮与每名对手各先手一局。本机测试不计线上 Bot 天梯分。

```sh
python -X utf8 .agents/skills/botzone/scripts/localai.py run --game Amazons --account ACCOUNT_ID --engine ./bot.exe --top 5 --pairs 1 --out artifacts/top5 --dry-run
python -X utf8 .agents/skills/botzone/scripts/localai.py status artifacts/top5
```

- `--top 5` 按榜单版本预览 10 局。指定单个对手改用 `--opponent BOT_ID`，默认最新提交。要打在榜版，另加 `--version VERSION_ID`，填 `ranked_version_id`。
- 已有[总榜选人](ladder.md)的 `plan` 清单时，`--ladder-plan` 必须配合 `--dry-run`。下面假定清单只有一名对手，计划共 2 局。

```sh
python -X utf8 .agents/skills/botzone/scripts/localai.py run --game Amazons --account ACCOUNT_ID --engine ./bot.exe --ladder-plan artifacts/plan.json --pairs 1 --out artifacts/paired --dry-run
python -X utf8 .agents/skills/botzone/scripts/localai.py status artifacts/paired
```

## 中断后查打完了哪些局

- 只问进度，对原目录执行 `status` 即止。它只读本地日志。`finished` 含中止局，`planned − finished` 是尚未记终局的场次。`remaining` 只数未登记 ID 的场次。`active` 在平台可能已结束。
- 要逐局明细，从 `events.jsonl` 的 `finished` 事件读取 `mid`，单列 `result=aborted`。要核实平台赛果，用 [对局回放](matches.md) 的 `report --series` 查原目录。`uncertain=true` 时可能漏掉尚未登记 ID 的对局，先按[恢复指南](recovery.md)核对，查进度无需续跑。

## 管理本地 AI 密钥

普通登录、预览配对和查询对战进度都无需密钥。只有实际对战需要 LocalAI 密钥。持久保存是可选的。先用以下命令离线查看配置，不解密、不联网、不开局。

```sh
python -X utf8 .agents/skills/botzone/scripts/localai.py key status
```

`saved_accounts` 列出有密钥文件的账号。`external` 表示环境变量提供了密钥，`external_account` 是环境中指定的账号或 `null`。`authenticated=null` 表示未在线验证。不要用开局或轮询验证密钥。

Windows 上，配置和清除时各选一条命令。提供 `ACCOUNT_ID` 可离线操作，无需登录。省略 ID 时在线核对[脚本登录账号](auth.md)。保存时由本人在可信终端核对账号后隐藏输入密钥。不要把密钥或完整接口地址放进聊天、命令参数、截图或日志。

```sh
python -X utf8 .agents/skills/botzone/scripts/localai.py key ACCOUNT_ID
python -X utf8 .agents/skills/botzone/scripts/localai.py key
```

密钥按账号用当前 Windows 用户的 DPAPI 加密保存，可跨项目复用。重新配置会替换本机副本。下列命令只清除目标账号的本机副本，保留登录会话、环境变量及平台密钥。退出登录也会保留本机密钥。

```sh
python -X utf8 .agents/skills/botzone/scripts/localai.py key clear ACCOUNT_ID
python -X utf8 .agents/skills/botzone/scripts/localai.py key clear
```

实际对战按顺序使用 `BOTZONE_LOCALAI_KEY`、对应账号的本机密钥或终端临时输入。`can_save=false` 的系统仅支持环境变量和临时输入。建议同时设置 `BOTZONE_USER_ID`，与对战账号冲突时停止。要保存密钥，先在终端取消密钥环境变量。收到 `LOCALAI_KEY_REQUIRED` 时请本人配置后再继续。

## 已授权才启动或续跑

`resume` 可实际开局。对照原目录的 `lineup.json` 和 `status` 核对账号、引擎、对手版本和局数，保持模型与配置不变。下例只继续 `artifacts/paired` 的两局计划。范围不符时停止。

```sh
python -X utf8 .agents/skills/botzone/scripts/localai.py resume artifacts/paired --account ACCOUNT_ID --engine ./bot.exe
```

如需暂停，在另一个终端执行 `stop artifacts/paired`，当前局结束后停止。[协议、凭据与异常恢复](recovery.md) · [运行环境与 ID](usage.md)
