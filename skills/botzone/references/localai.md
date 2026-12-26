# 本地 AI 与平台 Bot 单局对战

用已编译好的本地程序占一个席位，其余席位放线上 Bot。`play` **会实际创建一局**。先核对账号、程序、游戏、格式和席位顺序。用户只问用法、选人或预览时，列出席位和命令即止。不要用开局测试密钥或猜测程序格式。

## 怎么填命令

`localai.py play 游戏名 本地程序 simple或json 玩家0 玩家1 [玩家2 …]`

| 参数 | 作用 |
| --- | --- |
| 游戏名 | 直接填中文名、英文名或游戏 ID。脚本在开局前自动核对游戏和玩家人数 |
| 本地程序 | 可信的可执行文件路径，含空格时加引号。Linux 和 macOS 用有执行权限的 `./bot`，Windows 写完整文件名 `./bot.exe`。先在目标系统试跑，脚本保留当前工作目录 |
| `simple` 或 `json` | 必填，按本地程序读取和输出的格式选一个。普通或长时运行由程序自己决定 |
| 最后的玩家列表 | 按平台席位从 0 开始，恰好一个 `me`，其余每项填一个完整 Bot ID。席位的角色由游戏决定 |

以下示例各自独立，只有明确获准开局后才运行选定的一条。实际脚本路径见[运行环境与 ID](usage.md)。

**双人局**　Amazons 使用简单交互，本机在席位 0。要换到席位 1，交换最后两个参数。

```sh
python -X utf8 .agents/skills/botzone/scripts/localai.py play Amazons ./bot simple me BOT_ID
```

**三人局**　[叫分斗地主](https://wiki.botzone.org.cn/index.php?title=FightTheLandlord2)使用 JSON 交互，线上 Bot 分占席位 0 和 2，本机在席位 1。这一条命令只创建一局。

```sh
python -X utf8 .agents/skills/botzone/scripts/localai.py play FightTheLandlord2 ./player json BOT_ID me BOT_ID_2
```

**四人局**　麻将使用简单交互，本机在席位 3。

```sh
python -X utf8 .agents/skills/botzone/scripts/localai.py play Chinese-Standard-Mahjong ./mahjong simple BOT_ID BOT_ID_2 BOT_ID_3 me
```

**JSON 程序**　Ataxx 使用 JSON 交互，本机在席位 1。平台若发来四个坐标，脚本负责转换。其他游戏的支持范围见[程序交互](recovery.md)。

```sh
python -X utf8 .agents/skills/botzone/scripts/localai.py play Ataxx ./ataxx json BOT_ID me
```

每个 Bot ID 都按公开信息核对游戏并选取最新提交版本。查不到版本或最新版不可用就停止。最新提交可能与在榜版本不同。只打单局，不接受版本 ID、整张榜单或批量计划。

## 账号和结果

- 账号需在平台启用[本地 AI](https://wiki.botzone.org.cn/index.php?title=%E6%9C%AC%E5%9C%B0AI)。[脚本登录会话](auth.md)有效时，`play` 能自动取钥，无需手动保存密钥。
- 有脚本会话时先核实登录账号。若 `BOTZONE_USER_ID` 指向另一账号，即使已有密钥也会停止。会话损坏或失效时也会停止。请核对用户指定的账号，不自动切换、改环境或删除密钥。
- 没有脚本会话时，可用 `BOTZONE_USER_ID` 指定对战账号。未指定时，只有本机恰好保存一个账号的密钥且没有环境变量密钥，才会选该账号。用户明确要求使用已登录账号时，须先核实登录身份。
- 多账号或用户指定账号时先运行 `key check`，核对 `login_account`、`account_id` 和 `key_source`。账号不符合用户要求时不开局。`play` 自己也会重新核对，开局前显示账号和来源，最终结果包含相同字段。
- 创建后终端立即显示对局链接和本机席位。首手后显示普通或常驻。结束时标准输出是一条 JSON，含 `match_id`、`url`、`seat`、`players`、`scores`、`rank`、本机决策次数 `turns` 和平均本机耗时 `average_ms`。
- `scores` 与玩家列表顺序一致。双人比较分数得到 `win`、`loss` 或 `draw`。多人返回 `finished`，按分数从高到低给出本机名次，同分并列，不推断队伍胜负。平台中止为 `aborted`。
- 对局信息仅在内存中使用。结束或中断后凭链接核实，或用 [matches.py detail](matches.md) 查回放。`play` 不建本地记录目录，不自动续跑。遇到问题见[中断处理](recovery.md)。

## 自动获取本地 AI 密钥

普通登录、查榜和看回放都无需密钥。`play` 依次使用 `BOTZONE_LOCALAI_KEY`、对应账号的本机密钥、已登录账号管理页提供的 LocalAI 连接地址。自动读取的密钥只供当前对局使用，不保存、不打印。已有本机密钥损坏时先核对，不自动替换。

| 需要确认什么 | 命令 | 会访问平台吗 |
| --- | --- | --- |
| 本机有没有配置密钥 | `key status` | 离线，只查文件名和环境配置，不解密 |
| 对战用哪个账号、哪种密钥，能否自动获取 | `key check` | 有会话时只读「我的 Bots」页面，不开局 |

```sh
python -X utf8 .agents/skills/botzone/scripts/localai.py key status
python -X utf8 .agents/skills/botzone/scripts/localai.py key check
```

`key status` 的 `saved_accounts` 只列出当前环境能看到密钥文件的账号。Windows 上若已有配置却查不到，先用 `auth.py status` [检查用户环境](usage.md#windows-与-codex)，不要重新保存或清除密钥。`external` 只表示是否设置了 `BOTZONE_LOCALAI_KEY`。`external_account` 独立显示 `BOTZONE_USER_ID`，即使 `external=false` 也要核对。只查配置不会验证登录身份。

| `key check` 返回字段 | 怎么理解 |
| --- | --- |
| `login_account` | 核实过的脚本登录账号。没有会话时为 `null` |
| `account_id` | 当前配置下实际选中的对战账号 |
| `key_source` | `environment` 环境变量、`saved` 本机副本、`online` 管理页自动获取、`prompt` 需要本人在终端输入 |
| `available` | `true` 表示能从登录账号的管理页自动获取。没有会话时为 `false`，仍可使用已配置的密钥 |

例如 `available=true` 且 `key_source=saved` 表示能自动获取，但本局将优先使用本机副本。`key check` 不解密本机密钥，不验证手动填写的值。`authenticated=null` 表示尚未向对战接口验证密钥。禁止用开局或轮询验证。

登录过期时，若有外部 `BOTZONE_COOKIE`，先请本人核对或取消失效的覆盖，再用 `auth.py whoami` 检查原会话。仍需登录时请本人在可信终端运行 `auth.py login`。管理页缺少连接地址时核对本地 AI 设置，不自动启用或重置。

## 手动配置和清除

已登录时通常无需手动配置。仅在本人希望长期保存时使用 `key`，配置和清除时各选一条命令。提供 `ACCOUNT_ID` 可离线操作，无需登录。省略 ID 时在线核对[脚本登录账号](auth.md)，与 `BOTZONE_USER_ID` 冲突则停止。多账号清除密钥时使用已确认的 `key clear ACCOUNT_ID`，不要猜测目标。保存时由本人在可信终端核对账号后隐藏输入密钥。不要把密钥或完整接口地址放进聊天、命令参数、截图或日志。

```sh
python -X utf8 .agents/skills/botzone/scripts/localai.py key ACCOUNT_ID
python -X utf8 .agents/skills/botzone/scripts/localai.py key
```

Linux 和 macOS 会在本人输入前提示，密钥以**未加密**文件保存到 `~/.local/state/crystaskills/localai-ACCOUNT_ID.key`，权限为 `0600`。不想保存可按 Ctrl+C 取消。Windows 使用当前用户的 DPAPI 加密保存。密钥按账号分开，可跨项目复用。重新配置会替换本机副本。下列命令只清除目标账号的本机副本，保留登录会话、环境变量及平台密钥。退出登录也会保留本机密钥。

```sh
python -X utf8 .agents/skills/botzone/scripts/localai.py key clear ACCOUNT_ID
python -X utf8 .agents/skills/botzone/scripts/localai.py key clear
```

**只想用一次**时，无需执行 `key ACCOUNT_ID`。已登录可自动获取。没有脚本会话时，用 `BOTZONE_USER_ID` 指定账号。如果没有对应的本机密钥，也没有 `BOTZONE_LOCALAI_KEY`，获准执行 `play` 时可以在本人终端隐藏输入一次，密钥不保存。无人值守时缺少凭据就停止。

使用 `BOTZONE_LOCALAI_KEY` 时建议同时设置 `BOTZONE_USER_ID`。要手动保存密钥，先在终端取消密钥环境变量。清除本机副本后，已登录账号仍可自动获取密钥。
