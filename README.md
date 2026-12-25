# CrystaSkills

## Botzone

| Skill | 功能 |
| --- | --- |
| [botzone-ranking](skills/botzone-ranking/SKILL.md) | 查游戏、排行区间、作者和版本 ID |
| [botzone-history](skills/botzone-history/SKILL.md) | 查 Bot、版本列表、源码、差异和批量导出 |
| [botzone-localai](skills/botzone-localai/SKILL.md) | 本地引擎对战线上 Bot，安排换色、暂停和恢复 |
| [botzone-matches](skills/botzone-matches/SKILL.md) | 筛选公开对局、解析回放、按对手版本和执色生成批量战报 |
| [botzone-deploy](skills/botzone-deploy/SKILL.md) | 打包并分离模型与搜索配置、核验回读、记录发版及线上编译和运行状态 |

使用 Python 3.9 或更高版本。脚本只依赖标准库，统一输出 JSON。查询和预览无需安装额外的 Python 包。编译 Rust 或 C++ 源码时需要对应编译器。

从本仓库根目录运行以下命令，将整组 Skill 和共享的 `skills/_botzone/` 复制到目标项目的 `.agents/skills/`。已有文件内容不同时，先检查差异，确认要覆盖后才添加 `--update`。更新不会删除目标目录中的其他文件。

```sh
python install.py --project ../CrystaPly
python -m unittest discover -s tests -v
```

公开信息通过匿名 HTTPS 获取。查询自己的 Bot 可使用已登录的内置浏览器，或通过已在本机配置的 `BOTZONE_COOKIE` 进行显式私有查询。不要在聊天、源码、配置或日志中粘贴会话信息。请将下载的个人代码和模型放在本地受控目录。

本地 AI 对战使用官方 runmatch 和 localai 接口，预览仅查询公开对手。实际开局需要明确授权，凭据从本机隐藏输入或 `BOTZONE_LOCALAI_KEY` 获取。用 botzone-matches 的 report 命令核验回放，平台胜负包含超时，支持离线复算。

发版脚本负责本地准备和核验。线上发版需明确指示，使用 Botzone 官方网页完成。离线测试使用模拟数据，不连接账号或上传文件。
