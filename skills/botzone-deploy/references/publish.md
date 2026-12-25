# 网页提交、版本回执与异常处理

`deploy.py` 只准备、核验和记录。实际上传和提交通过官方网页完成，只做用户已授权的动作。用户要求纯脚本时，停在未支持的网页步骤。

## 提交前

1. 在[我的 Bot](https://www.botzone.org.cn/mybots)核对登录账号、游戏、新建或更新、Bot 名和 ID。匿名 `audit` 无法核实浏览器当前登录者。已有回执先查 `status`，防止重复提交。
2. 更新优先用 `--from-release`。若手动指定目标，`prepare` 同时带 `--bot-id BOT_ID --base-version-id VERSION_ID`、当前 `--visibility private` 或 `public`，以及实际游戏、名称、语言、交互和描述。`VERSION_ID` 用更新前最新提交的复制 ID。未提供描述时默认使用游戏名。需要保留原简介时显式传入，长度 1 至 100 个字符。
3. **上传前查目标**。以下示例更新 `submissions/demo-02`。核对 `phase=before_update`、`conflicts` 为空、`description_change` 与意图一致。存储版此时尚未回读，`ready_for_update=false` 属预期。

```sh
python -X utf8 .agents/skills/botzone-deploy/scripts/deploy.py audit submissions/demo-02 --author-id ACCOUNT_ID
```

4. **存储版上传与回读**。在[管理存储空间](https://www.botzone.org.cn/userfiles)核对账号、容量和版本目录。网页根目录即 `data/`。只上传 `amazons/版本名/` 下的模型与配置。同账号所有 Bot 共享存储。遇同名文件先回读，相同可复用，不同则换新路径重新打包。按[回读规则](storage.md)下载至独立目录。
5. **最后核验**。下列两条按任务选一条。新建看 `verify` 的 `ready_to_submit=true`。更新必须重跑 `audit`，须 `phase=before_update` 且 `ready_for_update=true`。存储版更新另看 `downloads=complete`。非存储版省略 `--download-dir`。有冲突或目标改变时停下核对。

```sh
python -X utf8 .agents/skills/botzone-deploy/scripts/deploy.py verify submissions/demo-01 --download-dir artifacts/readback-01
python -X utf8 .agents/skills/botzone-deploy/scripts/deploy.py audit submissions/demo-02 --author-id ACCOUNT_ID --download-dir artifacts/readback-02
```

6. 新建选“创建新 Bot”，更新只点目标 Bot 的加号。核实源码指纹、编译器、简介、简单交互、长时运行和开源选项。闭源版不得勾选开源。只提交清单中的单文件源码，绝不上传整个目录、训练检查点或原始配置。

## 结果与恢复

提交一次。遇超时、返回不明先查版本列表，勿重复提交。确认实际新增版本后，用列表中的 Bot ID、数字版本号、复制 ID 记录回执。下例假设新版本为 v1，`NEW_VERSION_ID` 填新版本的复制 ID，不能复用基线 ID。保留原回执。

```sh
python -X utf8 .agents/skills/botzone-deploy/scripts/deploy.py record submissions/demo-02 --bot-id BOT_ID --version 1 --version-id NEW_VERSION_ID
python -X utf8 .agents/skills/botzone-deploy/scripts/deploy.py audit submissions/demo-02 --author-id ACCOUNT_ID
```

- `record` 记录人工确认的创建事实。`audit` 的 `phase=published` 只表示本地已有回执，还要核对 `metadata_match` 和 `conflicts`。核验榜单另用 $botzone-ranking 的 `ranked_version_id`，已上榜不要重复切换。
- 只在已有获准的同版本自测时给 `audit` 加 `--selftest MATCH_ID`。它核对列表和回放，标准 Amazons 还验证走法与终局。必要时增加 `--pages` 或使用 `--before`。版本来源见 `version_source`。
- `status` 只读本地证据。已确认的独立编译结果可用 `observe` 记录，缺少编译回执时保留未知并另报实战推断。运行记录要核对同一复制 ID、实际对局和判定。胜负与运行成功分开报告。

```sh
python -X utf8 .agents/skills/botzone-deploy/scripts/deploy.py observe submissions/demo-02 --version-id NEW_VERSION_ID --compilation passed
python -X utf8 .agents/skills/botzone-deploy/scripts/deploy.py observe submissions/demo-02 --version-id NEW_VERSION_ID --runtime passed --match-id MATCH_ID
```

保留旧资源供回滚。未获授权不切换版本、禁用旧版、改可见性、变更天梯或创建对局。
