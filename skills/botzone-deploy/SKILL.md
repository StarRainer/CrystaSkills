---
name: botzone-deploy
description: "把 CrystaPly Rust 工作区打成单文件，或校验 Rust、C++、Python 单文件 Bot，生成发版清单并预览。用户要求发布时通过 Botzone 网页创建或更新 Bot 并记录版本。"
---

# Botzone 打包和发版

## 本地准备

以项目根目录为工作目录，用 Python 3.9+ 执行本 Skill 的 `scripts/deploy.py`，把示例中的脚本名换成绝对路径。保留同级 `../_botzone/`。Windows 的 python 为商店别名时可按 `$botzone-ranking` 的说明找到 Codex 自带的解释器。需要编译时使用当前工程的 Rust 或 G++ 工具链。

```sh
python -X utf8 scripts/deploy.py prepare --project . --game Amazons --name CrystaPly --out submissions/local-01 --smoke
python -X utf8 scripts/deploy.py prepare --source bot.cpp --language cpp17 --game Ataxx --name Example --simple-io --out submissions/local-02
python -X utf8 scripts/deploy.py verify submissions/local-01
```

- `--project` 适配 CrystaPly 的 engine、games/amazons 和 botzone 三包布局。单文件模式使用 `--source`，支持 `rs`、`cpp17`、`cpp17a`、`py36`。只编译可信的本地源码。`--smoke` 会运行当前 CrystaPly 的开局样例，限已信任的本地项目。Python 使用语法检查。`--skip-check` 仅供离线预览，并明确指出未编译。
- 明确是更新时提供 `--bot-id`，不要按同名创建副本。核对 `--description`、`--simple-io`、`--persistent`、`--visibility`。新 Bot 默认私有，更新默认保持可见性。`--model` 可重复，只记录模型指纹，模型上传另行处理。输出必须使用新的目录。
- 返回打包文件、检查结果、目标和 `manifest.json`。用户仅要求准备、编译或预览时到此结束。准备操作没有联网发版功能。

## 用户要求发布时

1. 使用浏览器插件打开已登录的 [我的 Bot](https://www.botzone.org.cn/mybots)。核准账号、游戏、Bot 名与 ID、新建或更新、准备上传的文件及可见性。若缺少授权或目标不明确，在实际变更前补齐。不要通过页面立即生效的选项意外改变旧版本、开源状态或天梯设置。
2. 上传前重新运行 `verify`，对照预览中的 SHA-256。如代码、目标或设置有变化，重新核对授权。创建用“创建新 Bot”，更新用指定 Bot 的加号。按照浏览器文件上传规范选择生成的源码文件和对应编译器，核对输入方式及描述。当前 CrystaPly 需要简单交互并关闭长时运行。若遇验证码，按浏览器当前授权流程处理。
3. 仅提交一次。遇超时或结果不明，先回到版本列表检查，禁止盲目重试。分开报告上传、编译和天梯状态。未经要求不要切换天梯、禁用旧版本或开局。
4. 用版本列表核实实际 Bot ID、数字版本号和复制 ID。执行 `record <发版目录> --bot-id <Bot ID> --version <版本号> --version-id <复制 ID>` 保存本地 `receipt.json`。该命令仅记录网页结果。已有回执时保留原件。需要复核实际源码时，按 `$botzone-history` 下载该版本并与清单比对。
