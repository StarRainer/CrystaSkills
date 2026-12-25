# 发布、版本回执与异常处理

## 确定目标

1. 复用[已核实的账号](auth.md)。用 `whoami` 核对 `ACCOUNT_ID` 和目标作者。确认新建或更新、游戏、名称、描述、可见性和交互设置。先用 `deploy.py status` 检查包是否已经发布。
2. 按[成品登记指南](deploy.md)准备一个新目录。更新可用 `--from-release`，或显式指定 `--bot-id BOT_ID --base-version-id VERSION_ID` 和现有的 `--visibility private` 或 `public`。基线用更新前最新的版本复制 ID。保留原简介时显式传入。更新只提交新版本，无法更改原 Bot 设置。
3. 更新先用下列命令查 `phase=before_update`、`conflicts` 为空且 `description_change` 符合预期。存储版未回读时 `ready_for_update=false` 属预期。新建跳过此步，先核对本人同游戏下没有同名 Bot。

```sh
python -X utf8 .agents/skills/botzone/scripts/deploy.py audit submissions/demo-02 --author-id ACCOUNT_ID
```

## 上传资源与提交

- 有存储资源时，先按[管理存储](storage.md)预览拟新增文件，只在授权范围内上传、回读。普通单文件包跳过此步。
- `publish` 预览复核账号、目标、表单、清单和本地检查。存储版还会在线回读全部资源。下例更新现有 Bot，新建时改用对应的目录。核对 `ready_to_submit=true`、`expected_version`、简介、交互设置和可见性。

```sh
python -X utf8 .agents/skills/botzone/scripts/deploy.py publish submissions/demo-02 --author-id ACCOUNT_ID --dry-run
```

获得本次发布授权后，把 `--dry-run` 换成 `--apply`。公开源码须得到明确许可，再加 `--allow-public`。闭源包保持 `private`。提交前不要同时从其他客户端修改同一目标。只发送清单中的单文件源码，保留旧资源。

## 核对与恢复

`status` 的 `submission_pending=true` 表示尚未核实。脚本在发送前独占创建 `submission.pending.json`。成功后核对账号、设置、版本和源码 SHA-256，写入 `receipt.json`。版本创建、编译、运行、上榜分别报告。已提交但超时、响应异常或回执缺失时，保持原目录。仅在存在待确认文件时使用下面的命令，只读核实远端并补记本地回执。

```sh
python -X utf8 .agents/skills/botzone/scripts/deploy.py publish submissions/demo-02 --author-id ACCOUNT_ID --reconcile
```

无法确认时查[版本列表](history.md)，保留待确认文件，不自动重提。也可以在[我的 Bot](https://www.botzone.org.cn/mybots)核对实际版本。对已人工确认且缺回执的版本，用 `record` 填入实际 Bot ID、数字版本号和新复制 ID。例中假设新版本为 v1。

```sh
python -X utf8 .agents/skills/botzone/scripts/deploy.py record submissions/demo-02 --bot-id BOT_ID --version 1 --version-id NEW_VERSION_ID
python -X utf8 .agents/skills/botzone/scripts/deploy.py audit submissions/demo-02 --author-id ACCOUNT_ID
```

- `record` 记录人工确认的创建事实。`audit` 的 `phase=published` 只表示本地已有回执，还要核对 `metadata_match` 和 `conflicts`。核验榜单另用 [查排名](ranking.md) 的 `ranked_version_id`，已上榜不要重复切换。
- 只在已有获准的同版本自测时给 `audit` 加 `--selftest MATCH_ID`。它核对列表和回放，确认席位、版本、比分和平台判定。需要核对具体棋规时，将 `matches.py replay MATCH_ID --turns` 的结果交给项目的离线验证工具。必要时增加 `--pages` 或使用 `--before`。版本来源见 `version_source`。
- `status` 只读本地证据。已确认的独立编译结果可用 `observe` 记录，缺少编译回执时保留未知并另报实战推断。运行记录要核对同一复制 ID、实际对局和判定。胜负与运行成功分开报告。

```sh
python -X utf8 .agents/skills/botzone/scripts/deploy.py observe submissions/demo-02 --version-id NEW_VERSION_ID --compilation passed
python -X utf8 .agents/skills/botzone/scripts/deploy.py observe submissions/demo-02 --version-id NEW_VERSION_ID --runtime passed --match-id MATCH_ID
```

保留旧资源供回滚。未获授权不切换版本、禁用旧版、改可见性、变更天梯或创建对局。
