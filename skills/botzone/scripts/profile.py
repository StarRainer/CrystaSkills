"""Inspect public Botzone profiles and preview or apply one personal edit."""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _botzone import object_id, profiles, run, session
from _botzone.writes import apply_option


def arguments():
    parser = argparse.ArgumentParser(description="View profiles and update your site-wide nickname or avatar. "
                                                 "Changes default to a preview.")
    sub = parser.add_subparsers(dest="action", required=True)
    info = sub.add_parser("info", help="View your profile or the public profile of another account")
    info.add_argument("account", nargs="?", type=object_id, help="Omit to use the verified signed-in account")
    edit = sub.add_parser("edit", help="Preview or submit a single profile change", allow_abbrev=False)
    edit.add_argument("field", choices=("nickname", "avatar"))
    edit.add_argument("value", help="New nickname or path to a square PNG or JPEG image")
    apply_option(edit)
    return parser.parse_args()


def main():
    args = arguments()
    if args.action == "info":
        return profiles.info(args.account or session.Session().identity()["account_id"])
    return profiles.edit(args.field, args.value, args.apply)


if __name__ == "__main__":
    sys.exit(run(main))
