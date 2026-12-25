"""Non-interactive preflight for a manual ladder task. Never opens a match."""

import argparse
import json
import sys
from pathlib import Path
from tempfile import TemporaryFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _botzone import RateLimited, manual, page
from _botzone.challenge import directory, records
from _botzone.session import AuthRequired, Session


def storage(account):
    folder = directory(account)
    if folder.is_dir():
        pending = [op["request_id"] for op in records(folder).values() if op["event"] in ("sending", "submitted")]
    else:
        pending = []
    # Probe the actual store, or the nearest existing parent on a first run.
    parent = next(p for p in (folder, *folder.parents) if p.exists())
    with TemporaryFile(dir=parent) as probe:
        probe.write(b"ok")
        probe.flush()
    return pending


def diagnose(args):
    checks = {}
    report = dict(python=sys.version.split()[0], checks=checks, ready=False)
    redirected = manual.temporary_profile()
    if redirected:
        report["redirected_appdata"] = True
    try:
        client = Session()
        checks["session"] = "available"
    except AuthRequired:
        checks["session"] = "not_visible" if redirected else "missing_or_invalid"
    except (ValueError, OSError, KeyError):
        checks["session"] = "inaccessible"

    step = "network"
    try:
        page("/games", timeout=10)
        checks[step] = "ok"
        if checks["session"] != "available":
            return report
        step = "identity"
        listing = client.html("/mybots")
        author = client.identity(listing)["account_id"]
        if args.author_id and args.author_id != author:
            checks[step] = "wrong_account"
            return report
        checks[step] = "ok"
        report["author_id"] = author
        step = "journal"
        if redirected:
            checks[step] = "temporary"
            return report
        pending = storage(author)
        checks[step] = "pending" if pending else "ok"
        if pending:
            report["pending"] = pending
        step = "target"
        me = manual.target(client, args, listing)
        me = manual.ranked(me, me["game_id"])
        report["bot"] = me
        checks[step] = "ok"
        step = "opponents"
        result = manual.roster(client, me)
        checks[step] = result["reason"] or "ok"
        report.update(quota=result["quota"], candidates=len(result["candidates"]))
        if args.strategy or args.opponent:
            step = "choice"
            manual.select(result, args)
            checks[step] = result["reason"] or "ok"
            report["selected"] = result["selected"]
        report["ready"] = not pending and not result["reason"]
    except RateLimited:
        checks[step] = "rate_limited"
    except AuthRequired:
        checks[step] = "login_expired_or_denied"
    except (ValueError, OSError, KeyError, TypeError, AttributeError, IndexError):
        checks[step] = {"network": "unreachable", "journal": "unusable", "target": "unverified",
                        "opponents": "unverified_form", "choice": "unverified_rank"}.get(step, "unverified")
    return report


def main():
    parser = argparse.ArgumentParser(description="只读核对网络、会话、身份、记录目录和手动天梯资格。")
    manual.arguments(parser)
    return diagnose(parser.parse_args())


if __name__ == "__main__":
    result = main()
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    sys.exit(0 if result["ready"] else 1)
