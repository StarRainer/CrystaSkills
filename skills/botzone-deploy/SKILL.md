---
name: botzone-deploy
description: "打包 Botzone 单文件和模型，本地测试续弈与重启恢复。按授权网页发布，核对线上最新版、回执和已有自测。"
---

# Botzone 打包与发布

## 先选任务

- 只打包或本地验证，执行 `prepare`、`verify` 后停止。检查本地回执用 `status`。只看 Bot 当前的长时运行开关用 $botzone-history。
- 核对已发版本用 `audit`，只读本地文件和公开信息。它不会登录、开局或上传。
- 发布用[网页提交流程](references/publish.md)。沿用用户明确授权的范围和次数，分别核对资源上传、提交、自测、天梯操作。发版不包含批量备份或删除旧 Bot。

## 准备提交件

仅编译可信的本地源码。固定工作树、模型和配置。选择最强版时核对相同预算、换色和独立开局的成绩，说明样本局限。输出使用新目录。

```sh
python -X utf8 .agents/skills/botzone-deploy/scripts/deploy.py prepare --project . --game Amazons --name Demo --visibility private --out submissions/demo --smoke
python -X utf8 .agents/skills/botzone-deploy/scripts/deploy.py verify submissions/demo
```

上例为新建普通单次运行版。独立源码改用 `--source`。神经网络常驻版、复用旧回执或检查下载请看[模型与长时运行](references/storage.md)。入口不兼容时核对工作树，不要关闭长时运行来绕过检查。

## 区分新建和更新

| 任务 | 检查与放行条件 |
| --- | --- |
| 新建 | 本地 `verify` 的 `ready_to_submit=true`。再核对登录账号和新建目标 |
| 更新 | `prepare` 优先用 `--from-release`。先对照作者账号运行 `audit`，发现 `conflicts` 即停止。提交前重跑 `audit`，须同时满足 `phase=before_update` 和 `ready_for_update=true` |
| 存储版 | 先核对目标再上传资源。回读前即使无冲突也不能提交。最后一次 `verify` 或 `audit` 必须带 `--download-dir`，两个文件下载完成且内容一致才继续 |

`verify` 只校验本地文件和所给回读，不能证明线上版本一致。语言不兼容时报告冲突，不自动退榜、删除或重建。核对描述变更、开源状态、简单交互和长时运行设置后，只提交一次。

## 核对已发布版本

```sh
python -X utf8 .agents/skills/botzone-deploy/scripts/deploy.py status submissions/demo
python -X utf8 .agents/skills/botzone-deploy/scripts/deploy.py audit submissions/demo --author-id ACCOUNT_ID
```

- 已有回执时，`audit` 对照线上最新版。确认 `phase=published`、`metadata_match=true` 且复制 ID 一致。`remote.persistent` 是当前开关。`status` 的 `local_check=compiled+persistent` 仅证明该包通过本地续弈及重启测试。缺证据时报告未知，线上回放不能证明进程全程常驻。
- 已有同版双方自测时可加 `--selftest MATCH_ID`。`inferred_from_play` 表示由实战推断编译成功。分开汇报版本创建、编译、运行与上榜状态。

[登记回执与异常处理](references/publish.md) · [运行环境与 ID](../_botzone/usage.md)
