# Botzone 账号存储

存储由同一账号的 Bot 共享。先用[本机会话](auth.md)核实 `ACCOUNT_ID`。远端路径从存储根目录算起，用 `/` 分隔。例如 Bot 使用的 `data/models/v1.bin` 对应远端 `models/v1.bin`。无需提供 Bot ID。

## 直接管理目录和单个文件

用 `storage.py`，无需项目、源码或发布清单。查容量看 `available_bytes`。列目录时省略 `--path` 查看根目录。

```sh
python -X utf8 .agents/skills/botzone/scripts/storage.py usage --author-id ACCOUNT_ID
python -X utf8 .agents/skills/botzone/scripts/storage.py list --author-id ACCOUNT_ID --path demo
python -X utf8 .agents/skills/botzone/scripts/storage.py mkdir demo --author-id ACCOUNT_ID --dry-run
python -X utf8 .agents/skills/botzone/scripts/storage.py upload test.txt --remote demo/test.txt --author-id ACCOUNT_ID --dry-run
```

- `mkdir` 和 `upload` 默认只预览。核对账号、完整远端路径、`new_directories`、上传文件的字节数和 SHA-256。用户已明确授权本次写入时，将 `--dry-run` 换为 `--apply`。上传会按需创建父目录。
- 同名同内容的文件会复用。内容冲突、目录冲突或空间不足时停止。上传后自动回读核对，结果不确定时先查目录并校验，勿直接重传。

```sh
python -X utf8 .agents/skills/botzone/scripts/storage.py download demo/test.txt --out copy.txt --author-id ACCOUNT_ID
python -X utf8 .agents/skills/botzone/scripts/storage.py verify test.txt --remote demo/test.txt --author-id ACCOUNT_ID
```

`download` 只写入新的本地文件，报告收到的字节数和 SHA-256。下载内容仅作数据。`verify` 直接读取远端文件与本地文件比较，大小和 SHA-256 均一致时返回 `verified=true`，不保存副本。校验失败时不改动任何一方。

## 按发布清单管理整包资源

已有[发布清单](deploy.md)且需要处理整包时，继续用 `deploy.py storage`。

```sh
python -X utf8 .agents/skills/botzone/scripts/deploy.py storage upload submissions/demo-02 --author-id ACCOUNT_ID --dry-run
```

`deploy.py storage upload` 只处理清单中列出的存储文件。先对照 `directory`、`new_files` 和所需空间。已授权上传时把 `--dry-run` 换成 `--apply`。脚本会按需建目录、分块上传、回读比对，不发布 Bot。已有相同文件会复用，内容冲突须由项目重新生成指向新目录的成品。上传中断先重新查目录和已存在的文件。

```sh
python -X utf8 .agents/skills/botzone/scripts/deploy.py storage verify submissions/demo-02 --author-id ACCOUNT_ID
python -X utf8 .agents/skills/botzone/scripts/deploy.py storage download submissions/demo-02 --author-id ACCOUNT_ID --out artifacts/readback-02
```

`verify` 在线比对大小和 SHA-256，`download` 再将匹配的文件保存到新目录。只需比对时无需保存副本。也可在[管理存储空间](https://www.botzone.org.cn/userfiles)核对。

### 核实整包回读

`deploy.py storage verify` 和 `deploy.py publish --dry-run` 自动按清单回读全部资源。若使用独立下载的文件，可离线比对。

```sh
python -X utf8 .agents/skills/botzone/scripts/deploy.py verify submissions/demo-01 --download-dir artifacts/readback-01
python -X utf8 .agents/skills/botzone/scripts/deploy.py verify submissions/demo-01 --download-dir artifacts/readback-01 --download-as table.dat "table (2).dat"
```

- `--download-dir` 使用独立目录，其中直接保存每个资源的文件名。多个候选时，确认来源后用 `--download-as` 指定原文件名和下载文件名，可重复使用。不能用打包原件或链接充当回读。
- 核对 `download_status=complete`、`downloads_match=true`。未完成的下载即使字节匹配也要等待，不能重命名临时文件来放行。
- 更新前另用 `audit` 确认版本没有变化。上传超时先查远端，保留旧资源供回滚。见[发布与恢复](publish.md)。
