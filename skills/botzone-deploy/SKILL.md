---
name: botzone-deploy
description: "打包或校验 Botzone 单文件 Bot，为 CrystaPly 准备独立的模型和搜索配置，核验存储文件与版本回执，分别跟踪网页创建、线上编译和真实对局运行结果。获得授权后通过网页上传资源、创建或更新 Bot。"
---

# Botzone 打包和发版

在项目根目录使用 Python 3.9+ 运行本 Skill 的 `scripts/deploy.py`，将下文脚本名换成绝对路径。保留同级 `../_botzone/`。Windows 的 python 为商店别名时可按 `$botzone-ranking` 的说明找到 Codex 自带的解释器。只编译可信的本地源码。

## 本地准备

```sh
python -X utf8 scripts/deploy.py prepare --project . --game Amazons --name CrystaPly --out submissions/local-01 --smoke
python -X utf8 scripts/deploy.py prepare --source bot.cpp --language cpp17 --game Ataxx --name Example --simple-io --out submissions/local-02
python -X utf8 scripts/deploy.py verify submissions/local-01
```

- `--project` 适配 CrystaPly 的 engine、games/amazons 和 botzone 三包布局。单文件模式使用 `--source`，支持 rs、cpp17、cpp17a、py36。编译需要 Rust 或 G++，Python 使用语法检查。`--skip-check` 仅用于离线预览，报告时注明未编译。
- 明确更新时提供 `--bot-id`，避免同名新建。省略 `--description` 时以游戏名作为公开描述。显式描述去除首尾空白后需 1 至 100 个字符，不要写入私密信息。更新时需要保留原描述请显式传入。核对 `--simple-io`、`--persistent`、`--visibility`。新 Bot 的预览默认私有，更新默认保留原有可见性。使用新的本地输出目录。
- 仅要求准备、预览、编译或核验时，在本地报告目标、源码路径、检查结果和清单位置后停止。脚本全程离线。清单和回执仅供本地保存。

## CrystaPly 神经网络版

```sh
python -X utf8 scripts/deploy.py prepare --project . --game Amazons --name CrystaPly --data-version demo-01 --model checkpoints/demo/best.bin --runtime artifacts/demo/runtime.json --out submissions/demo-01 --smoke
python -X utf8 scripts/deploy.py verify submissions/demo-01
```

- 支持 CPAZNET1 至 CPAZNET4 格式，包含普通输入、领地输入和带全局特征的模型。打包检查文件长度及网络形状。请用匹配的引擎执行 `--smoke`，确认单文件程序能实际加载权重。
- 同时指定新版本目录名、一个导出的推理模型和本地运行配置。版本名用 1 至 48 个英文字母、数字、短横线或下划线，以字母或数字开头。仅传 `--model` 保留原有指纹记录行为，不会启用存储模式。
- 运行配置是 JSON 对象，必填 `CRYSTAPLY_PUCT_EXPLORATION`、`CRYSTAPLY_PUCT_FPU`（有限非负数）和 `CRYSTAPLY_TIME_MS`（正整数），可用数字字符串。可选的 `CRYSTAPLY_NN_MODEL` 本地路径会被忽略，以 `--model` 为准。不要在聊天、提交记录或日志中输出参数值。
- 仅版本路径写入 `submission.rs`。推理权重和二进制搜索配置分别放在 `data/amazons/<版本名>/model.bin` 与 `search.cfg`。`--smoke` 在临时目录编译，用缺文件和完整文件两种场景验证模型依赖及开局走法。发版前检查 `checks` 为 `compiled+opening`，并用 `verify` 复核源码及两个资源的大小与 SHA-256。
- 用户存储空间总计 256 MiB，同一账号下所有 Bot 都能读写。版本目录防止误覆盖，无法隔离同账号下的程序。真实参数只保留在受控目录，不得发布整个输出目录、训练检查点、原始配置或本地构建包。

## 获得明确授权后的网页操作

1. 在[我的 Bot](https://www.botzone.org.cn/mybots)核对账号、游戏、Bot 名与 ID、创建或更新、可见性和授权范围。分别确认资源上传与 Bot 提交是否已获授权。只授权一项时仅完成该项。不要切换现有版本的开源或天梯设置。
2. 存储模式先检查[管理存储空间](https://www.botzone.org.cn/userfiles)的账号、剩余容量和目标目录。网页根目录已是 `data/`，依次进入或创建 `amazons/<版本名>/`。按清单逐个上传两个资源，避免上传整个文件夹。若同名文件已存在，先回读比对，内容相同可复用，内容不同则改用新版本目录重新打包。保留旧版本文件供回滚。
3. 将网页回读的两个文件另存到独立的本地受控目录，运行 `verify <发版目录> --download-dir <回读目录>`。核对路径及 `download_status` 和 `downloads_match`。自动识别原文件名后附加 .crdownload、.part 或 .tmp 的临时文件。浏览器改名时仅在能确认来源的前提下用 `--model-download` 或 `--config-download` 指定回读目录内的临时文件名。即使 `content_matches` 为 true，pending 仍表示浏览器尚未完成。不得重命名临时文件充当已完成下载。无法回读时明确说明核验缺口，涉及私有模型时暂停提交。超时先检查远端状态，禁止盲目重传。回滚时根据旧回执核对旧版源码和资源，未经授权不切换版本。
4. 提交前重新运行 `verify <发版目录>`，存储模式需同时传入 `--download-dir <回读目录>`。仅在 `ready_to_submit` 为 true 后核对预览指纹、目标与可见性。旧清单描述为空时重新打包。存储模式还需通过开局测试与回读确认。若发生变化，重新核对授权。创建用“创建新 Bot”，更新用指定 Bot 的加号。遵守浏览器文件上传规范，仅提交生成的源码，选择对应编译器并核对描述。CrystaPly 使用简单交互、关闭长时运行。检查私有版未勾选开源。若遇验证码，按浏览器当前授权流程处理。
5. 仅提交一次。遇超时或结果不明先检查版本列表。分别报告资源核验、提交、编译和天梯状态。未经要求不要开局、禁用旧版本或切换天梯。
6. 根据版本列表核对 Bot ID、数字版本号和复制 ID。运行 `record <发版目录> --bot-id <Bot ID> --version <版本号> --version-id <复制 ID>` 保存本地 `receipt.json`。已有回执时保留原件。需要复核线上源码时，按 `$botzone-history` 下载指定版本并与清单比对。

## 追踪线上状态

`record` 只记录人工核对的版本创建事实。用 `status` 查看本地证据，没有回执表示本地未确认创建。旧回执仍可读取。线上编译与运行默认均为 unknown。查看网页编译结果后用 `observe` 追加状态，编译可以为 pending、passed 或 failed。记录线上运行时核对同一复制 ID 的真实对局与判定，传入 passed 或 failed 和对局 ID。对局胜负与运行成功与否分开判断。禁止用本地引擎对战、打包样例或其他版本的成绩代替。

```sh
python -X utf8 scripts/deploy.py status submissions/demo-01
python -X utf8 scripts/deploy.py observe submissions/demo-01 --version-id <复制ID> --compilation passed
python -X utf8 scripts/deploy.py observe submissions/demo-01 --version-id <复制ID> --runtime passed --match-id <对局ID>
```

上述命令仅用于本地记录和查看。追加的人工核验保留在 observations.jsonl，原始回执不变。所有线上操作仍需在用户授权范围内进行，不得为补齐状态擅自开局。
