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

需要模型的 Bot 应先用新目录上传并核验每个资源，保留旧版本所需的文件。确认源码中的路径对应同一账号下的文件后，再按 [Bot 管理](bot.md)单独预览提交。
