# CrystaSkills

## Botzone

| 想完成的任务 | 从哪里开始 |
| --- | --- |
| 现在第几、多少分、是否加入天梯？ | [查排名与积分](skills/botzone-ranking/SKILL.md) |
| 选上一名当对手，或持续记录积分变化 | [选天梯对手与跟踪积分](skills/botzone-ladder/SKILL.md)，只读，不开局 |
| 昨晚输给谁了？是否超时？ | [对局回放与战绩](skills/botzone-matches/SKILL.md) |
| 跟榜单前五轮流先手，或查上次跑到哪里 | [本机对战与进度](skills/botzone-localai/SKILL.md) |
| 是否开启长时运行？两版代码差在哪？ | [线上设置、版本与源码](skills/botzone-history/SKILL.md) |
| 准备提交、检查重启或核对已发布的版本 | [打包与发布](skills/botzone-deploy/SKILL.md) |

使用 Python 3.9 或更高版本。脚本只依赖标准库，统一输出 JSON。查询和预览无需安装额外的 Python 包。编译 Rust 或 C++ 源码时需要对应编译器。

从本仓库根目录运行以下命令，将整组 Skill 和共享的 `skills/_botzone/` 复制到目标项目的 `.agents/skills/`。已有文件内容不同时，先检查差异，确认要覆盖后才添加 `--update`。更新不会删除目标目录中的其他文件。

```sh
python install.py --project ../CrystaPly
python -m unittest discover -s tests -v
```

示例在安装后的项目根目录执行。参见[运行环境与 ID](skills/_botzone/usage.md)。公开信息通过匿名 HTTPS 获取。查询自己的 Bot 可使用已登录的内置浏览器，或通过已在本机配置的 `BOTZONE_COOKIE` 进行显式私有查询。不要在聊天、源码、配置或日志中粘贴会话信息。请将下载的个人代码和模型放在本地受控目录。

本地 AI 对战使用官方 runmatch 和 localai 接口，预览仅查询公开对手。实际开局需要明确授权，凭据从本机隐藏输入或 `BOTZONE_LOCALAI_KEY` 获取。用 botzone-matches 的 report 命令核验回放，平台胜负包含超时，支持离线复算。

发版脚本支持常驻进程多手及重启测试、资源回读校验、匿名核对目标与现有自测。天梯候选可传入本地 AI 的 --ladder-plan 生成预览，手动天梯计分挑战尚无脚本写入支持。线上发版需明确指示，使用 Botzone 官方网页完成。离线测试使用模拟数据，不连接账号或上传文件。

修改展示名或描述后，可用[八条常见请求](tests/discovery.md)复查入口是否清楚。
