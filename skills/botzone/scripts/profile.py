"""Inspect public Botzone profiles and preview or apply one personal edit."""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _botzone import object_id, profiles, run, session
from _botzone.writes import Once


def main():
    parser = argparse.ArgumentParser(description="查个人资料，修改本人全站昵称或头像。修改默认只预览。")
    sub = parser.add_subparsers(dest="action", required=True)
    info = sub.add_parser("info", help="查看本人或指定账号的公开资料")
    info.add_argument("account", nargs="?", type=object_id, help="省略时核对脚本登录账号")
    edit = sub.add_parser("edit", help="预览或提交一项个人资料修改", allow_abbrev=False)
    edit.add_argument("field", choices=("nickname", "avatar"))
    edit.add_argument("value", help="新昵称或本地正方形 PNG、JPEG 图片路径")
    edit.add_argument("--apply", action=Once, type=object_id, metavar="ACCOUNT_ID", help="核对预览及账号后提交一次")
    args = parser.parse_args()
    if args.action == "info":
        return profiles.info(args.account or session.Session().identity()["account_id"])
    return profiles.edit(args.field, args.value, args.apply)


if __name__ == "__main__":
    sys.exit(run(main))
