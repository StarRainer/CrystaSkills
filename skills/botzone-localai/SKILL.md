---
name: botzone-localai
description: "使用 Botzone 官方 runmatch 和 localai 接口让本地引擎对战线上 Bot，按排行榜或版本安排换色测试，支持预览、暂停、恢复和异常核对。"
---

# Botzone 本地 AI 对战

本 Skill 适用于一方在本机运行、另一方为线上 Bot 的双人对局。[官方协议](https://wiki.botzone.org.cn/index.php?title=%E6%9C%AC%E5%9C%B0AI)要求一方为 `me`。测试已发布的线上 Bot 与另一线上 Bot 时，保留用户指定的环境，使用普通游戏桌。查询现有对局用 `$botzone-matches`。

## 计划与授权

在本机项目目录用 Python 3.9+ 调用本 Skill 的 `scripts/localai.py`，将脚本名替换为绝对路径，保留同级 `../_botzone/`。先核对账号、游戏、可信引擎、对手和局数。预览会读取公开信息并写入新的本地目录，不创建对局。设置 `BOTZONE_USER_ID` 或使用 `--account` 指定 24 位账号 ID。

```sh
python scripts/localai.py run --game Amazons --engine ./bot.exe --top 10 --pairs 2 --out artifacts/demo --dry-run
python scripts/localai.py status artifacts/demo
```

- `--top N` 可结合 `--start`。用 `--opponent <BotID或排行榜唯一名称>` 指定单个对手，可加 `--version` 选择版本号或复制 ID。默认取最新版本。核对清单中的作者、Bot ID、版本号及复制 ID。不要靠显示名称区分重名 Bot。
- `--pairs` 是每个对手的换色轮数。每轮对同一对手先后手各一局，再换下一位。十个对手两轮共 40 局。实际赛程使用已保存的清单，恢复时不会刷新排名。
- 本地 AI 需要在 Botzone 的账号配置中启用。使用用户已配置的 `BOTZONE_LOCALAI_KEY` 或让用户在本机交互式终端的隐藏提示中输入。不要读取或输出整个密钥表单、截图、连接 URL、Cookie 或命令行密钥。配置账号、更换密钥需要单独授权。禁止提交密钥和对战目录。
- 只在用户明确授权开局且范围匹配时执行下列恢复命令，或直接用不带 `--dry-run` 的 run 新建并启动。引擎运行在当前工作目录。Windows 请选择本机受信任的 .exe 文件。Amazons 默认适配六坐标协议。其他双人游戏默认 simple，按回合号和交替历史输入，每回合输出单行。JSON 请求可使用 `--protocol json`，引擎须返回含 response 的对象。涉及特殊规则或持久化状态的游戏应先检查适配性。`--timeout-ms` 限制本机每手进程的等待时间。

```sh
python scripts/localai.py resume artifacts/demo --engine ./bot.exe
python scripts/localai.py stop artifacts/demo
```

## 异常与结果

串行开局，遵守平台等待时间。stop 允许当前局结束，resume 继续未完成的计划。遇到网络问题会重连并核对回放。若创建请求是否生效未知，先查“我的对局”，按账号、对手、版本、执色和创建时间确认。用 `resolve <目录> --match-id <对局ID>` 关联现有局。回放缺少版本 ID 时，只有人工核实具体场次与版本后才可补充 `--confirm-version`。连续重复请求或日志损坏会中止续跑，保留原始日志核查，避免重开。只有确认没有创建时才能用 `resolve <目录> --not-created`。两者都不自动创建新对局。无法确定时保留待核对状态。

本地清单记录引擎摘要、协议和对手版本。保持引擎依赖的外部模型与配置不变。事件日志区分本机进程耗时和接口等待时间，poll_retry 记录连接中断、空轮询和重复请求。网络异常本身不计判负，最终以平台比分和回放判定为准。用 `$botzone-matches` 复核回放，按平台比分统计全部已核验的对局，超时方判负。另列完整换色组、双方回合判定均为 OK 的结果，以及各方异常与未完成局。
