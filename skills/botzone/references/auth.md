# Botzone 本机会话

公开榜单和公开版本不需要账号。本人列表、私有源码、存储、发布预览和线上变更需要登录。项目根目录下可运行以下命令。

```sh
python -X utf8 .agents/skills/botzone/scripts/auth.py status
python -X utf8 .agents/skills/botzone/scripts/auth.py whoami
```

`status` 只检查本机，不解密凭据、不联网。`saved` 表示当前目录能否看到会话文件，`external` 表示是否设置了 `BOTZONE_COOKIE`，`authenticated` 始终为 `null`。这些字段都不能证明登录有效。

`profile_redirected` 表示是否识别出 Windows 临时目录标记（`#!sandbox.`）。为 `true` 时按 [Windows 与 Codex](usage.md#windows-与-codex) 恢复原环境，不要因 `saved=false` 要求重新登录。为 `false` 仅表示未识别到该标记，仍需核对系统用户和账号。

`whoami` 访问官方管理页，返回已登录的 `account_id`，可用于核对目标账号。登录过期会返回 `AUTH_REQUIRED`，不代表账号名下没有 Bot。

## 需要登录时

先复用已验证的会话。仅在未配置或登录失效时，让账号本人在可信的本地交互终端运行以下命令并输入邮箱和密码。普通对话框的回复会成为聊天消息，终端中的登录程序直接接收输入。密码输入隐藏，只发往 Botzone 的 HTTPS 登录地址。不要把密码或 Cookie 放进聊天、参数或日志。遇到额外验证时由本人完成。

```sh
python -X utf8 .agents/skills/botzone/scripts/auth.py login
```

Linux 和 macOS 会话保存在 `~/.local/state/crystaskills/botzone.session`，使用权限 `0600` 的未加密文件。文件必须属于本人，不能是符号链接，凭据目录不能允许其他用户写入。Windows 使用当前用户的 DPAPI 保存到本机应用数据目录。会话可用于此系统用户的其他项目，请只在可信电脑使用。已有的 `BOTZONE_COOKIE` 环境变量优先。脚本和网页登录状态彼此独立。

```sh
python -X utf8 .agents/skills/botzone/scripts/auth.py logout
```

这会移除脚本保存的本机会话。外部环境变量、服务端会话以及其他客户端仍可能有效。
