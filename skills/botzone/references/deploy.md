# 登记成品与发布 Bot

先找项目提供的单文件源码或成品目录。合并源文件、编译、准备模型和运行配置、验证棋规和进程重启都由项目负责。本工具只检查文件、发布目标和平台结果，不执行源码或清单中的命令。缺少成品时查看项目构建说明，不能以跳过测试或猜测设置代替。

## 本地登记

只准备发版时，到 `prepare`、`verify` 为止，无需登录。输入目录保持原样，输出使用新目录。发布目标、可见性和简介由本次请求或上次回执确定。默认新建闭源 Bot。

```sh
python -X utf8 .agents/skills/botzone/scripts/deploy.py prepare --bundle build/demo-01 --name Demo --visibility private --out submissions/demo-01
python -X utf8 .agents/skills/botzone/scripts/deploy.py verify submissions/demo-01
python -X utf8 .agents/skills/botzone/scripts/deploy.py prepare --bundle build/demo-02 --from-release submissions/demo-01 --visibility private --out submissions/demo-02
```

第三条用于更新，前提是第一版已经发布并有可核验回执。`--from-release` 沿用 Bot、描述、语言、可见性和交互设置，以旧复制 ID 为基线。存储版使用新的资源目录。手动更新须同时提供 `--bot-id`、`--base-version-id` 并明确 `--visibility`。如需更改描述，见[发布流程](publish.md)。

只有独立源码且没有存储资源时，指定平台表单中的语言编号和实际交互方式。以下示例假定项目已完成本地检查。仅在有依据时传 `--checked`，省略时允许离线登记，但禁止提交。长时运行另加 `--persistent`。

```sh
python -X utf8 .agents/skills/botzone/scripts/deploy.py prepare --source build/player.cpp --language cpp17 --game Ataxx --name Demo --simple-io --checked --out submissions/plain
```

## 项目交付格式

`--bundle` 目录包含 UTF-8 的 `build.json`、根目录下一个源码文件，以及可选的存储文件。下例的大小和 SHA-256 需替换为对应文件的实际值。

```json
{
  "game": "Ataxx",
  "language": "cpp17",
  "simple_io": true,
  "persistent": false,
  "checked": true,
  "artifact": "player.cpp",
  "bytes": 123,
  "sha256": "<源码指纹>",
  "storage": [
    {"path": "data/demo/v2/table.dat", "bytes": 456, "sha256": "<资源指纹>"}
  ]
}
```

- `checked=true` 是项目对该版本的检查声明。Skill 按清单比对文件的大小和 SHA-256。只读取清单中指定的源码与资源，忽略其他文件和构建指令。
- 无存储时省略 `storage` 或传空数组。资源位于 `data/` 下同一独立子目录。路径用正斜线，各段用英文字母、数字、短横线、下划线或点，不能以点开头或结尾。文件名不区分大小写时也应唯一，不能使用临时下载后缀。源码上限 4 MiB，资源总量上限 256 MiB，另需核对实际可用空间。
- `prepare` 写入本地发布目录和 `manifest.json`。旧版 `manifest.json` 与回执可直接用 `status`、`audit` 核对。原 `--project`、`--model`、`--runtime` 和 `--smoke` 等构建选项已移出发布入口。

## 核实与发布

```sh
python -X utf8 .agents/skills/botzone/scripts/deploy.py status submissions/demo-01
python -X utf8 .agents/skills/botzone/scripts/deploy.py audit submissions/demo-01 --author-id ACCOUNT_ID
python -X utf8 .agents/skills/botzone/scripts/deploy.py audit submissions/demo-02 --author-id ACCOUNT_ID --download-dir artifacts/readback-02
```

- `status` 只读本地记录。`local_check=project` 表示项目声明检查通过，`manual` 表示使用者已确认。具体编译和重启测试看项目报告。
- `verify` 只核对本地文件和提供的回读。存储文件尚未回读时 `ready_to_submit=false` 属预期。先看[存储指南](storage.md)。
- `audit` 只读公开信息和本地文件。更新前核对作者、版本、设置和描述。已有回执时，核对 `phase=published`、`metadata_match=true` 和复制 ID。线上开关不能证明进程全程常驻。
- 上传、提交、公开源码、自测、天梯操作分别核对授权。按[发布流程](publish.md)预览、执行或恢复待确认提交。只需查长时运行开关时看[设置与版本](history.md)。
