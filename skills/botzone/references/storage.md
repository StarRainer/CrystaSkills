# Botzone 账号存储

账号存储由同一账号的 Bot 共享。直接操作文件用 `storage.py`，无需 Bot ID、项目源码或发布清单。查询和预览沿用[当前会话](auth.md)，用结果中的 `author_id` 核对账号。路径从存储根目录算起，例如 Bot 使用的 `data/models/v1.bin` 对应远端 `models/v1.bin`。

## 查询、下载和校验

```sh
python -X utf8 .agents/skills/botzone/scripts/storage.py usage
python -X utf8 .agents/skills/botzone/scripts/storage.py list
python -X utf8 .agents/skills/botzone/scripts/storage.py list demo
python -X utf8 .agents/skills/botzone/scripts/storage.py download demo/test.txt copy.txt
python -X utf8 .agents/skills/botzone/scripts/storage.py verify test.txt demo/test.txt
```

- `usage` 返回可用字节数 `available_bytes`。`list` 省略路径时列出根目录。
- `download 远端文件 本地文件` 只写入新文件，返回字节数和 SHA-256。下载内容仅作数据，不执行。
- `verify 本地文件 远端文件` 在线比对大小和 SHA-256，一致时返回 `verified=true`，不保存副本。

## 建目录、上传、复制、移动和重命名

以下命令只预览。核对账号、源、目标、文件指纹和将要创建的目录。只有用户已明确授权本次远端操作时，才在原命令末尾加 `--apply ACCOUNT_ID`，填入已核实的账号 ID。账号不符时停止。

```sh
python -X utf8 .agents/skills/botzone/scripts/storage.py mkdir demo/archive
python -X utf8 .agents/skills/botzone/scripts/storage.py upload test.txt demo/test.txt
python -X utf8 .agents/skills/botzone/scripts/storage.py copy demo/test.txt demo/backup.txt
python -X utf8 .agents/skills/botzone/scripts/storage.py move demo/test.txt demo/archive/test.txt
python -X utf8 .agents/skills/botzone/scripts/storage.py rename demo/test.txt final.txt
```

- `upload 本地文件 远端文件` 按需创建父目录。已存在且同内容的文件会复用，内容冲突即停止。上传后自动回读校验。
- `copy` 和 `move` 的两个参数都是远端完整路径，先源后目标。`rename` 的第二个参数只填同级新名称。支持文件和整目录，包含空子目录。拒绝覆盖、合并目录或将目录移入自身。
- 复制通过本机读取和上传，需要足够空间容纳完整副本。移动和重命名会在目标回读通过且源未变后逐项删除源。操作期间避免其他程序写入两端。中断可能留下部分副本或尚未移除的源文件，先查两端目录和内容，勿直接重试。

## 删除文件或目录

```sh
python -X utf8 .agents/skills/botzone/scripts/storage.py delete demo/test.txt
python -X utf8 .agents/skills/botzone/scripts/storage.py delete demo/archive
```

1. 先预览。向用户列出 `entries` 中的全部文件和目录，并说明影响同账号使用这些路径的 Bot。根目录不可删除。
2. 单个文件或空目录在用户明确授权后加 `--apply ACCOUNT_ID` 执行。
3. 非空目录须展示完整清单后，单独取得用户对递归删除的确认。此前不得执行。确认后用 `delete 远端目录 确认码 --apply ACCOUNT_ID`，确认码取自该次预览的 `confirmation`，不可自行编造。账号、路径或内容变化导致确认失效时，重新预览并再次确认。
4. 脚本逐项删除并回查，最后只删除已清空的目录。失败时已完成的删除无法自动撤销，请核对剩余内容，勿自动重试。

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
