# Botzone 打包与发布

## 先选任务

- 只准备新建或更新包时，执行 `prepare`、`verify` 后停止，无需联网或 `audit`。检查本地回执用 `status`。只看 Bot 当前的长时运行开关用 [版本与源码](history.md)。
- 核对已发版本用 `audit`，只读本地文件和公开信息。它不会登录、开局或上传。
- 新建、更新或恢复提交用[发布流程](publish.md)的 `publish`，管理文件用[存储指南](storage.md)的 `storage`。沿用用户明确授权的范围和次数，分别核对资源上传、提交、自测、天梯操作。发版不包含批量备份或删除旧 Bot。

## 准备提交件

仅编译可信的本地源码。固定工作树、模型和配置。选择最强版时核对相同预算、换色和独立开局的成绩，说明样本局限。输出使用新目录。

```sh
python -X utf8 .agents/skills/botzone/scripts/deploy.py prepare --project . --game Amazons --name Demo --visibility private --out submissions/demo --smoke
python -X utf8 .agents/skills/botzone/scripts/deploy.py verify submissions/demo
```

上例为新建普通单次运行版。独立源码改用 `--source`。神经网络常驻版、复用旧回执或检查下载请看[模型与长时运行](storage.md)。入口不兼容时核对工作树，不要关闭长时运行来绕过检查。

## 核对发布条件

新建时检查账号、游戏和同名冲突。更新时核对 `audit` 返回的作者、原 Bot ID、最新版本复制 ID 和设置。存储版先核对目标，授权上传后回读。`publish --dry-run` 自动核对远端内容，手头已有独立下载时也可做本地验证。

```sh
python -X utf8 .agents/skills/botzone/scripts/deploy.py verify submissions/demo-01 --download-dir artifacts/readback-01
python -X utf8 .agents/skills/botzone/scripts/deploy.py audit submissions/demo-02 --author-id ACCOUNT_ID --download-dir artifacts/readback-02
```

`verify` 只核对本地文件和提供的回读，无法确认线上目标。语言或交互模式有冲突时停止，不自动退榜、删除或重建。

## 核对已发布版本

```sh
python -X utf8 .agents/skills/botzone/scripts/deploy.py status submissions/demo
python -X utf8 .agents/skills/botzone/scripts/deploy.py audit submissions/demo --author-id ACCOUNT_ID
```

- 已有回执时，`audit` 对照线上最新版。确认 `phase=published`、`metadata_match=true` 且复制 ID 一致。`remote.persistent` 是当前开关。`status` 的 `local_check=compiled+persistent` 仅证明该包通过本地续弈及重启测试。缺证据时报告未知，线上回放不能证明进程全程常驻。
- 已有同版双方自测时可加 `--selftest MATCH_ID`。`inferred_from_play` 表示由实战推断编译成功。分开汇报版本创建、编译、运行与上榜状态。

[登记回执与异常处理](publish.md) · [运行环境与 ID](usage.md)
