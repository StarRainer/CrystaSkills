# 本地 AI 对战的进程、凭据与恢复

## 开局前

- Botzone 账号需启用本地 AI。`--account` 可由本机 `BOTZONE_USER_ID` 提供。实际开局时仅使用预配置的 `BOTZONE_LOCALAI_KEY` 或可信终端的隐藏输入。更改账号设置、重置密钥另需授权。
- `--ladder-plan` 只用于 `run --dry-run`。清单作者必须匹配账号，脚本复核游戏、对手和版本。不手改 `lineup.json`。恢复时不刷新榜单，游戏、引擎、外部模型和配置均应与原计划一致。
- 预览后按[原目录恢复](../SKILL.md)，不要把预览命令去掉参数再跑一次。

## 本机程序

每手新启进程，输入完整历史，读取单行应答。不要直接用带常驻标记的提交程序。Windows 用可信的本地 .exe，工作目录为启动脚本时所在目录。`--timeout-ms` 限制本机每手等待时间。

Amazons 默认使用六坐标。其他双人游戏默认 `simple`，按回合号和交替历史输入。需要 JSON 时用 `--protocol json`，输出须含 `response`。

## 开局结果不明

`status` 里的 `active` 是已登记且本地尚未记终局的对局 ID。`uncertain=true` 表示开局请求结果待核实。先暂停，在“我的对局”按时间、对手、版本和席位核对。确认某局确实属于这份计划后才关联。

```sh
python -X utf8 .agents/skills/botzone-localai/scripts/localai.py resolve artifacts/paired --match-id MATCH_ID
```

仅在回放缺版本 ID 且已人工核实版本时加 `--confirm-version`。仅确定平台未创建时才改用 `--not-created`。两种处理本身均不开局。无法确定、日志损坏或请求重复时保留原日志并停止。

按平台等待时间串行对局。`poll_retry` 是轮询重试，网络异常不等于超时判负。已结束的成绩用 $botzone-matches 核验。
