# 模型、长时运行与回读

## 管理账号文件

通过[本机会话](auth.md)核实账号。存储由同账号的 Bot 共享，根目录对应 `data/`。查容量用 `usage`，剩余字节数看 `available_bytes`。列目录用 `list`，省略 `--path` 查看根目录。

```sh
python -X utf8 .agents/skills/botzone/scripts/deploy.py storage usage --author-id ACCOUNT_ID
python -X utf8 .agents/skills/botzone/scripts/deploy.py storage list --author-id ACCOUNT_ID --path amazons
python -X utf8 .agents/skills/botzone/scripts/deploy.py storage upload submissions/demo-02 --author-id ACCOUNT_ID --dry-run
```

`upload` 只处理已打包的 `model.bin` 和 `search.cfg`。先对照 `directory`、`new_files` 和所需空间。已授权上传时把 `--dry-run` 换成 `--apply`。脚本会按需建目录、分块上传、回读比对，不发布 Bot。已有相同文件会复用，内容冲突须换新目录重新打包。上传中断先重新查目录和已存在的文件。

```sh
python -X utf8 .agents/skills/botzone/scripts/deploy.py storage verify submissions/demo-02 --author-id ACCOUNT_ID
python -X utf8 .agents/skills/botzone/scripts/deploy.py storage download submissions/demo-02 --author-id ACCOUNT_ID --out artifacts/readback-02
```

`verify` 在线比对大小和 SHA-256，`download` 再将匹配的文件保存到新目录。只需比对时无需保存副本。也可在[管理存储空间](https://www.botzone.org.cn/userfiles)核对。

## 选对打包方式

`--project` 仅适用于 CrystaPly 的 Rust Amazons 三包布局。其他项目先核实模型加载方式。选定支持存储和逐手输入的工作树，替换示例中的 `.`。只传 `--model` 仅记录文件指纹。存储版需同时提供一个模型、运行配置和独立的资源版本目录。

新建闭源常驻版的本地示例

```sh
python -X utf8 .agents/skills/botzone/scripts/deploy.py prepare --project . --game Amazons --name Demo --description "♪" --visibility private --persistent --model checkpoints/demo/best.bin --runtime artifacts/demo/runtime.json --data-version demo-01 --out submissions/demo-01 --smoke
```

更新同一闭源常驻 Bot。旧目录须有可核验的清单与回执。显式指定闭源和常驻可提前发现旧设置冲突。

```sh
python -X utf8 .agents/skills/botzone/scripts/deploy.py prepare --project . --from-release submissions/demo-01 --visibility private --persistent --model checkpoints/demo2/best.bin --runtime artifacts/demo2/runtime.json --data-version demo-02 --out submissions/demo-02 --smoke
```

- `--from-release` 沿用旧 Bot、描述、语言、可见性和交互设置，以旧复制 ID 为基线。资源须使用新目录。要改描述、旧清单可见性未锁定或没有回执时，按[手动指定目标](publish.md)准备。
- 存储版编译显式选 `--persistent` 或 `--single-run`，也可从回执继承。常驻模式要求逐手读取、刷新输出、长时运行标记和重启恢复。仅对单次协议使用 `--single-run`。
- 独立源码用 `--source`，支持 rs、cpp17、cpp17a、py36。可信的 Rust 或 C++ 常驻程序可用 `--game Amazons --simple-io --persistent --smoke` 检查。`--skip-check` 仅用于离线预览。

## 模型和配置

支持 CPAZNET1 至 CPAZNET4。资源版本名为 1 至 48 个字母、数字、短横线或下划线，以字母或数字开头。模型路径按 `--model` 取值。运行配置是 JSON 对象，允许以下字段。

| 字段 | 约束 |
| --- | --- |
| `CRYSTAPLY_PUCT_EXPLORATION`、`CRYSTAPLY_PUCT_FPU` | 必填，有限非负数 |
| `CRYSTAPLY_TIME_MS` | 必填，正整数 |
| `CRYSTAPLY_NN_MODEL` | 可选，忽略其中的本地路径 |

数字可用字符串。不要在聊天、日志或提交中输出真实参数。`submission.rs` 仅绑定目录。两个资源为 `data/amazons/版本名/model.bin` 和同目录的 `search.cfg`。

## 验证结果

`--smoke` 在临时目录验证缺模型、缺配置、两者均缺和资源齐全的行为。常驻版还会移开临时资源副本，验证双手续弈、拒绝非法历史和双方重启，共八手。常驻版要求 `compiled+persistent`，单次存储版要求 `compiled+opening`。测试超时只用于防挂起，发版前另验平台限时。

只准备包时，到本地 `verify` 为止。存储文件尚未回读，`ready_to_submit=false` 属预期。

已获授权上传时，先按[发布步骤](publish.md)核对在线目标。若采用本地回读核查，将远端下载的两个文件放进独立目录，核对路径、大小和 SHA-256。

- 新建看 `verify` 的 `download_status=complete`、`downloads_match=true` 和 `ready_to_submit=true`。
- 更新看 `audit` 的 `downloads=complete`、`phase=before_update` 和 `ready_for_update=true`。原始资源或链接不能替代回读。
- `pending` 即使字节匹配仍须等待下载完成，不能重命名 .crdownload、.part、.tmp 来放行。
- 浏览器生成多个副本时，只有确认来源后才用 `--config-download "search (2).cfg"` 或 `--model-download` 指定本次文件。两个参数与 `--download-dir` 同用。
- 失败或超时先查远端，无法证实上传完整就暂停，不盲目重传。
