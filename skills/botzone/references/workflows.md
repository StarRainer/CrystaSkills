# 从准备资源到发布和上榜

构建、编译和本地测试由项目完成。只使用已准备好的单文件源码、用户指定的资源和远端路径。下文示例每条命令均省略 `python -X utf8 .agents/skills/botzone/scripts/`。执行参数只在用户授权、预览通过后使用。操作中断或遇到待确认记录时转到[异常恢复](troubleshooting.md)。

## 选择操作顺序

| 用户的目标 | 核实账号和目标后，依次完成 |
| --- | --- |
| 新建或发版 | 核实依赖的模型和配置 → 预览并提交源码 → 回读核实 |
| 同名重建 | 备份所有版本 → 预检新 Bot → 核实资源 → 单独确认删除 → 再次预检 → 新建并核实 |
| 还要上榜 | 核对参赛版本 → 预览 → 单独确认积分风险 → 上榜并回查 |

## 先确认账号、目标和已经完成的步骤

1. `auth.py whoami` 在线确认账号。需要登录时按[账号指南](auth.md)处理。
2. `bot.py pending` 查看这个账号在本机待核实的 Bot 和天梯操作。涉及文件时还要查 `storage.py usage` 的 `pending_uploads`。另一终端正在处理时先协调，关联记录未核实前停止新写入。
3. `bot.py list --game Ataxx --name Demo` 按游戏和名称定位。已有 Bot 可用 `bot.py versions BOT_ID` 一次取得设置和全部版本。即使名称相同，不同游戏或账号的 Bot 也是不同目标。新建时若没有同名 Bot，继续预检即可。对已有 Bot 操作时，不能唯一确认就询问，不能按返回顺序代选。
4. 涉及天梯时用 `ladder.py status BOT_ID` 核对实际参赛版本。一次只操作一个已确定的目标。

## 核实外部资源

在提交源码或删除旧 Bot **之前** 完成以下步骤。旧版仍可能引用共享存储里的文件，使用新的路径，保留旧资源。

1. 逐个预览，例如 `storage.py upload model.bin models/v2/model.bin` 和 `storage.py upload config.json models/v2/config.json`。对照项目给出的路径和摘要。程序路径 `data/models/v2/model.bin` 对应存储路径 `models/v2/model.bin`。
2. 用户同意后分别追加 `--apply ACCOUNT_ID`。按[存储回执](storage.md)核对同一账号、完整路径、字节数、SHA-256、实际上传或复用及远端核验。已有有效回执时无需立即重复下载。
3. 任一文件存在冲突、账号不符或结果未知，先停止后续操作。用 `storage.py verify 本地文件 远端路径` 核实，不能覆盖旧文件或盲目重传。

## 创建闭源 Bot 或给已有 Bot 发版

- 新建前可用 `bot.py check Ataxx Demo` 查询游戏、编译器编号、控件及名称冲突。完整预检和提交预览是不同操作。
- 新建示例为 `bot.py create Ataxx Demo rs simple player.rs --persistent`。默认闭源。普通运行省略 `--persistent`，JSON 交互将 `simple` 换成 `json`。
- 已有 Bot 发版用 `bot.py publish BOT_ID player.rs`，沿用语言、交互、长时运行和可见性。预览显示开源而用户要闭源时立即停止。若要继续公开，先按 [Bot 管理](bot.md)单独取得公开授权，再加 `--public` 重新预览。
- 核对预览账号、目标、原版本、目标版本、源码摘要和设置。只有 `ready_to_submit=true` 且已获提交授权，才给核对过的预览命令追加 `--apply ACCOUNT_ID`。
- 只有 `status=verified`、`source_verified=true`、`settings_verified=true` 才继续。保留回执中的 `sha256` 和下表各字段。源码已核实不能证明编译或运行成功。

## 删除后同名重建

仅在用户明确要求替换整个 Bot 时使用。只想更新代码时用 `publish`。

1. 核实旧 ID、设置、游戏、天梯和版本列表。使用 `bot.py export OLD_BOT_ID backups all --private` 导出本人闭源 Bot 的全部源码。备份目录应受保护且放在版本控制之外。逐个匹配版本 ID、文件、大小和摘要。若预期 11 个版本，必须全部核实，不能只看目录存在。

   **导出中断时**，保留原目录。原目录中的 Bot ID 子目录已存在，复用它会失败。例如只缺版本号 3 和 4，可用 `bot.py export OLD_BOT_ID backups-retry 3 4 --private` 导出到新的受控目录。对照版本列表核实两处备份后再继续。

2. 用准备好的文件执行 `bot.py check Ataxx Demo rs simple player.rs --persistent`。检查 `complete=true`、`only_name_conflict=true` 且唯一占名 ID 就是旧 ID。其他问题先解决。同名何时释放以及能否编译均无法预先保证。
3. **先上传并核实全部资源**（见[核实外部资源](#核实外部资源)）。再用 `bot.py delete OLD_BOT_ID` 预览，将 `version_count` 和 `version_ids` 与备份逐版比对，版本有变化时重新备份。展示账号、旧 ID、游戏、名称、所有版本、开源和在榜状态及无法恢复的风险。暂停，单独询问是否删除。确认码不等于授权。不得自行退榜。
4. 单独获准后用 `bot.py delete OLD_BOT_ID 确认码 --apply ACCOUNT_ID`。只有本人列表已移除、详情明确标记删除才能继续。超时仅用 `bot.py delete OLD_BOT_ID --reconcile`。
5. 再次完整预检，确认 `ready_to_create=true`。按上文新建并核实。必须使用新回执的 Bot ID 和版本 ID，不能把旧 ID 带到后续步骤。运行设置异常时先完成[定向修复](troubleshooting.md)。

## 将刚发布的最新版加入天梯

`join` 不能指定历史版本。如果发布后又有新版本，停下核对目标。

先查 `ladder.py status NEW_BOT_ID`。用下表比对发布回执、上榜预览和最终查询。关键字段缺失或不一致就停止。

| 发布或修复成功的回执 | `ladder.py status` | `ladder.py join` 预览 |
| --- | --- | --- |
| `account_id` | `author_id` | `account_id` |
| `bot_id`、`game_id`、`version_id` | 同名字段 | 同名字段 |
| `settings.simple_io` | `simple_io` | `simple_io` |
| `settings.persistent` | `persistent` | `persistent` |
| `settings.open_source` | `open_source` | `open_source` |

有间隔、换了终端或其他操作者可能动过资源时，逐个用 `storage.py verify` 核对原摘要。目标版本已经在榜且检查通过即可结束。旧版在榜、同游戏另一个 Bot 在榜或版本冲突时停下，不自动退榜再上榜。

使用 `ladder.py join NEW_BOT_ID` 预览。核对新 ID 和版本，明确获得上榜授权及积分可能清零的风险确认，才可追加 `--apply ACCOUNT_ID --accept-score-reset`。结果未知只能用 `ladder.py join NEW_BOT_ID --reconcile`。最终确认 `ranked=true`、`latest_on_ladder=true`、`ranked_version_id` 与发布的 `version_id` 相同。详见[天梯管理](ladder.md)。
