# CrystaSkills

这里收录我给 Codex 写的 Skill。每个 Skill 都把一类任务的 **操作指南** 和 **可直接运行的脚本** 放在一起。你可以用中文告诉 Codex 想做什么，也可以自己在终端运行脚本。

[试用 Botzone](#在你的项目里试用)  ·  [查看操作指南](skills/botzone/SKILL.md)  ·  [更新已有安装](#更新已有安装)  ·  [参与开发](#参与开发)

## 目前收录的 Skill · Botzone

[Botzone](https://www.botzone.org.cn/) 是让程序同场竞技的平台。你写的参赛程序叫 **Bot**，参加计分比赛、争取排名叫 **打天梯**。用这个 Skill，你可以从挑选游戏开始，一直用到复盘比赛和提交新版本。

> **安装后发给 Codex，无需登录 Botzone**
>
> `$botzone 帮我找出只支持两人对战的游戏。`
>
> 助手会查公开游戏目录，列出人数固定为两人的游戏。支持两到四人的游戏会被排除，人数不明的会单独说明。

| 你想做什么 | 可以直接问 Codex | 需要什么 |
| --- | --- | --- |
| 了解游戏 | 「亚马逊棋第一回合会收到什么输入？」 | [游戏名称](skills/botzone/references/game.md) |
| 排查超时 | 「这局我的 Bot 在第几次行动时超时了？」 | [公开回放链接](skills/botzone/references/matches.md)和自己的席位 |
| 了解对手 | 「我的 Bot 现在能挑战谁？先别打。」 | [登录脚本](skills/botzone/references/auth.md)，且本人 Bot 的最新版已[在榜](skills/botzone/references/ladder.md) |
| 准备发版 | 「核对模型和配置，预览新版本，保持闭源。」 | 本人账号、[单文件源码和资源](skills/botzone/references/workflows.md) |

还能[用本机程序对战](skills/botzone/references/localai.md)、[比较 Bot 版本](skills/botzone/references/bot.md)、[管理文件](skills/botzone/references/storage.md)和[更新个人资料](skills/botzone/references/profile.md)。源码合并、编译和本地测试由你的项目完成。

## 在你的项目里试用

**1. 在终端确认 Python 能运行。** 需要 Python 3.12 或更高版本，运行时只用标准库。Linux 和 macOS 可试 `python3 --version`，Windows 可试 `py -3.12 --version` 或 `python --version`。下文的 `python3` 都换成你刚验证过的命令。

如果 Windows 打开应用商店、找不到命令或提示无法访问文件，先按[PowerShell 解释器检查](skills/botzone/references/usage.md#windows-与-codex)试试已有的 Python 和 Codex 自带的运行环境。都不可用时再从 [Python 官网](https://www.python.org/downloads/) 安装。

**2. 取得 CrystaSkills。** 如果已经下载，直接进入包含 `install.py` 的目录。首次下载可在终端运行以下命令，也可以在 GitHub 选择 **Code → Download ZIP**，解压后进入该目录。

```sh
git clone https://github.com/StarRainer/CrystaSkills.git
cd CrystaSkills
```

**3. 安装到你的项目。** 把 `../my-project` 换成你的项目目录，也可以用绝对路径，例如 `E:\Projects\My Bot`。**还没写 Bot 也能试用**，先新建一个空文件夹，把它的路径填进去即可。

```sh
python3 -X utf8 install.py --project "../my-project"
```

安装器把文件放进目标项目的 `.agents/skills/botzone/`。看到 `Installed` 或 `Botzone is up to date.` 就表示安装完成。

**4. 在 Codex 里打开目标项目。** 将下面这行发到 Codex 对话框。`$botzone` 用来点名这个 Skill。这次查询需要联网，无需登录 Botzone。

> `$botzone 帮我找出只支持两人对战的游戏。`

若不确定 Codex 是否找到这个 Skill，请让它说出所读指南的路径，核对是否为目标项目里的 `.agents/skills/botzone/SKILL.md`。

<details>
<summary>直接在终端使用脚本</summary>

在目标项目根目录运行以下命令。第一条离线显示英文帮助，第二条联网获取完整游戏目录并输出 JSON。筛选固定双人游戏时，只保留 `min_players` 和 `max_players` 都等于 `2` 的条目。

```sh
python3 -X utf8 .agents/skills/botzone/scripts/game.py --help
python3 -X utf8 .agents/skills/botzone/scripts/game.py list
```

</details>

<details>
<summary>怎样避免把个人安装提交到 Git？</summary>

个人安装不需要提交。如果项目用 Git，可在目标项目的 `.git/info/exclude` 加一行 `/.agents/` 忽略本机安装与备份。已纳入版本控制的文件不受此规则影响。

</details>

## 使用自己的账号

浏览器和脚本分别登录。需要操作本人账号时，在可信终端按[登录指南](skills/botzone/references/auth.md)操作。脚本通过 HTTPS 向 Botzone 验证身份。同一系统用户下的其他项目也可使用本机保存的会话。请勿把密码、Cookie 或密钥发到聊天里。

- 发布、修改资料、写入账号存储和天梯变更都要[先预览再执行](skills/botzone/references/usage.md#预览和执行)。删除整个 Bot、递归删除、公开或保持公开源码、上下榜的积分风险需要单独确认。
- **本机对战的 `play` 会直接开局。** 想先看看用法，可以说「只给命令，先别开局」。
- 提交后没有收到回复时，先[核实上一次操作](skills/botzone/references/troubleshooting.md)，避免重复提交。

## 更新已有安装

有未确认的操作时，先在目标项目按[接手与回查指南](skills/botzone/references/troubleshooting.md#从另一个终端接手)核实。检查是否改过本地 Skill，再回到 CrystaSkills 仓库，切到想安装的版本后运行以下命令。

```sh
python3 -X utf8 install.py --project "../my-project" --update
```

内容相同时不会改写文件。内容不同时，安装器会把原 Skill 目录备份到目标项目的 `.agents/backups/bz-…/botzone/`，再替换整个 Botzone Skill。备份不含账号会话和项目源码。

## 参与开发

[命令入口](skills/botzone/scripts/)负责解析参数，[共享实现](skills/botzone/scripts/_botzone/)负责平台交互，[分项指南](skills/botzone/references/)解释如何使用。

请回到 **CrystaSkills 仓库根目录** 运行离线测试。其他检查和开发依赖见[开发约定](AGENTS.md)。

```sh
python3 -m unittest discover -s tests -v
```

离线测试使用模拟数据。另有一套[用户请求与盲测题](tests/discovery.md)，用来检查新助手能否找到入口、完成任务并在需要确认时停下。
