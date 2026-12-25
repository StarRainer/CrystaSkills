# Botzone 手动天梯预检

在将来运行任务的本机项目目录、同一 Windows 用户和相同权限下执行。检查 Python、联网、会话、账号、记录目录及候选。脚本只读访问网站，使用自动清理的本地临时文件检查记录目录写入能力。不会登录、创建对局或修改权限。

```sh
python -X utf8 .agents/skills/botzone/scripts/doctor.py --game 亚马逊棋 --strategy highest
python -X utf8 .agents/skills/botzone/scripts/doctor.py BOT_ID --author-id ACCOUNT_ID --version-id VERSION_ID
```

Windows 可直接使用只读入口，命令仅支持 `doctor` 和 `opponents`。优先选 Codex 随附的 Python，跳过 Microsoft Store 别名。仅在可信的本机环境中使用。

```powershell
& .\.agents\skills\botzone\scripts\ladder.ps1 -Mode doctor -Game Amazons -Strategy highest
```

`ready=true` 且退出码为 0 表示这次预检通过。它不授予开局权限，也无法证明定时环境或实际提交已验证。失败时按 `checks` 处理，脚本退出码为 1。重点区分以下情况。

| 结果 | 处理 |
| --- | --- |
| `redirected_appdata`、`session=not_visible` | Windows 沙箱可能把用户目录重定向到临时位置。在获准的固定用户环境中复测，避免重复登录或丢失防重记录 |
| `missing_or_invalid`、`inaccessible` | 先检查运行身份和[会话配置](auth.md)，不要把凭据写入命令、任务提示或日志 |
| `network=unreachable`、`rate_limited` | 分别检查官网网络权限或暂停请求 |
| `login_expired_or_denied`、`wrong_account` | 停止操作。必要时由本人在可信终端重新登录 |
| `journal=pending`、`unusable` | 用原编号回查，或检查记录目录和完整性。不要清空目录重试 |
| `target=unverified` | 核对本人列表、游戏名、Bot ID、在榜状态和版本 |
| `unverified_form`、`unverified_rank` | 无法确认可选资格或名次，不能猜测或改查总榜代替 |
| `quota_exhausted`、`empty`、`unavailable` | 本批次无可执行的挑战，报告原因并停止 |

## 无人值守前

- 用本地项目模式，确保运行时电脑及桌面应用可用。独立 worktree 可能缺少未入库的 `.agents/`。在新的无历史会话里用相同环境先验收预检和选人，不能依赖交互批复。
- 先检查[默认沙箱权限](https://learn.chatgpt.com/docs/automations?surface=app)。需要例外时，按[命令规则](https://learn.chatgpt.com/docs/agent-configuration/rules)单独审核受保护的固定入口、依赖和参数。不要放行通用解释器、PowerShell 命令串或可被工作区改写的脚本。路径自动发现的启动器只用于便捷调用，不作为宽泛白名单。
- 授权中写明账号、Bot、版本、策略、次数和停止条件。参数不全只读退出。每次逻辑操作的请求编号必须跨重试保持不变，不能靠当前秒数重新生成。仍需人工确认时报告阻塞，不改权限或自行切换执行环境。

### 单独检验只读命令权限

下面是本地 Codex 规则的审阅样例。仅在安装目录、解释器和导入的模块都受信任且任务无法修改它们时考虑使用。先在临时文件中将两个绝对路径替换为本机实际路径，保持参数逐项对应。示例不会随安装生效。

```python
prefix_rule(
    pattern=["PYTHON_EXE", "-I", "-S", "-B", "-X", "utf8", "DOCTOR_SCRIPT"],
    decision="allow",
)
prefix_rule(
    pattern=["PYTHON_EXE", "-I", "-S", "-B", "-X", "utf8", "LADDER_SCRIPT", "opponents"],
    decision="allow",
)
```

用 `codex execpolicy check --rules TEST_RULES --` 后接真实命令的完整参数列表检验。预检和查询应匹配，`ladder.py challenge`、`join`、`leave` 和单独的解释器都不得匹配。规则匹配命令前缀，需检查实际启动器是否又包装了一层 shell。匹配测试无法替代目标环境中的真实只读试跑。若仍受管理策略限制，报告限制。

[手动天梯](ladder.md) · [运行环境与 ID](usage.md)
