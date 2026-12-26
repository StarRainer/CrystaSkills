# Botzone 个人资料

## 查看资料

```sh
python -X utf8 .agents/skills/botzone/scripts/profile.py info
python -X utf8 .agents/skills/botzone/scripts/profile.py info ACCOUNT_ID
```

省略账号时用[本机会话](auth.md)确认本人。指定账号时匿名读取公开主页，不切换登录账号。返回 `account_id`、全站昵称 `nickname`、头像链接 `avatar`、等级 `level`、注册时间 `created_at` 和主页 `source`。没有显示的等级和时间为 `null`。仅核对登录身份用 `auth.py whoami`。查这个人的 Bot 用 `bot.py list ACCOUNT_ID`。

## 修改自己的昵称或头像

```sh
python -X utf8 .agents/skills/botzone/scripts/profile.py edit nickname MoonChime
python -X utf8 .agents/skills/botzone/scripts/profile.py edit avatar "./images/my avatar.png"
```

- 每次只预览一项。只问用法时给命令即可。用户说“改名”但没说明是个人昵称、小组昵称还是 Bot 名称时先问清。这里仅支持本人全站昵称和头像。
- 昵称长度 3 至 18 个字符，可用常用汉字、英文字母、数字和下划线，不能以数字开头。重名等限制由平台判断。
- 头像使用本地正方形 PNG 或 JPEG。脚本支持最大 12 MiB 的头像，检查文件结构和尺寸，不裁剪或转换。提交会发送整个文件，含可能保留的图片元数据。预览会联网核实登录账号、公开主页和当前头像。新图片只在本机读取，不会上传。预览展示文件名、格式、尺寸、字节数和摘要。
- 展示账号、当前昵称和此项变更。头像预览中 `avatar` 是当前头像链接，`before` 是线上文件摘要。若 `change_required=false` 则无需提交。确认用户授权本次公开变更后，才在同一命令末尾加 `--apply ACCOUNT_ID`，ID 取自预览。
- 在同一终端或任务中执行本次预览的修改。脚本核对账号、现有值、目标值或图片内容，变化后请重新预览。预览不更改平台资料。提交只发送一项，预览只能使用一次。

提交后自动回查。提交超时或响应无法识别时，只读核对一次。若昵称或头像文件与目标完全一致，返回已核实的结果，`acknowledged=false` 表示未收到明确成功回执。头像的 `verification=exact_bytes` 表示文件一致，`avatar_changed` 仅表示平台已接受且头像内容发生变化，平台可能重新编码图片，不能保证逐字节一致。仍无法核实或进程中断时，只用 `profile.py info ACCOUNT_ID` 查预览时的账号，查看昵称或打开头像链接刷新核对，禁止自动重提。不要索取密码或调用 Bot 设置来修改资料。
