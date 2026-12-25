# 项目资源存储与回读

## 管理账号文件

通过[本机会话](auth.md)核实账号。存储由同账号的 Bot 共享，根目录对应 `data/`。查容量用 `usage`，剩余字节数看 `available_bytes`。列目录用 `list`，省略 `--path` 查看根目录。

```sh
python -X utf8 .agents/skills/botzone/scripts/deploy.py storage usage --author-id ACCOUNT_ID
python -X utf8 .agents/skills/botzone/scripts/deploy.py storage list --author-id ACCOUNT_ID --path demo
python -X utf8 .agents/skills/botzone/scripts/deploy.py storage upload submissions/demo-02 --author-id ACCOUNT_ID --dry-run
```

`upload` 只处理[发布清单](deploy.md)中列出的存储文件。先对照 `directory`、`new_files` 和所需空间。已授权上传时把 `--dry-run` 换成 `--apply`。脚本会按需建目录、分块上传、回读比对，不发布 Bot。已有相同文件会复用，内容冲突须由项目重新生成指向新目录的成品。上传中断先重新查目录和已存在的文件。

```sh
python -X utf8 .agents/skills/botzone/scripts/deploy.py storage verify submissions/demo-02 --author-id ACCOUNT_ID
python -X utf8 .agents/skills/botzone/scripts/deploy.py storage download submissions/demo-02 --author-id ACCOUNT_ID --out artifacts/readback-02
```

`verify` 在线比对大小和 SHA-256，`download` 再将匹配的文件保存到新目录。只需比对时无需保存副本。也可在[管理存储空间](https://www.botzone.org.cn/userfiles)核对。

## 核实回读

`storage verify` 和 `publish --dry-run` 自动按清单回读全部资源。若使用独立下载的文件，可离线比对。

```sh
python -X utf8 .agents/skills/botzone/scripts/deploy.py verify submissions/demo-01 --download-dir artifacts/readback-01
python -X utf8 .agents/skills/botzone/scripts/deploy.py verify submissions/demo-01 --download-dir artifacts/readback-01 --download-as table.dat "table (2).dat"
```

- `--download-dir` 使用独立目录，其中直接保存每个资源的文件名。多个候选时，确认来源后用 `--download-as` 指定原文件名和下载文件名，可重复使用。不能用打包原件或链接充当回读。
- 核对 `download_status=complete`、`downloads_match=true`。未完成的下载即使字节匹配也要等待，不能重命名临时文件来放行。
- 更新前另用 `audit` 确认版本没有变化。上传超时先查远端，保留旧资源供回滚。见[发布与恢复](publish.md)。
