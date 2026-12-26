"""Serialize account storage mutations and keep evidence for an interrupted upload."""

import hashlib
from contextlib import contextmanager

from . import session, writes


def affected(args):
    yield args.remote
    if hasattr(args, "target"):
        if args.action == "rename":
            parent, separator, _ = args.remote.rpartition("/")
            yield parent + separator + args.target
        else:
            yield args.target


def overlaps(a, b):
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


@contextmanager
def locked(args, account):
    if not getattr(args, "apply", None) and args.action not in ("usage", "upload", "verify"):
        yield None, []
        return
    folder = session.location().parent.resolve() / "storage" / account
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with writes.exclusive(folder):
        plans = []
        for path in sorted(folder.glob("*.json")):
            state = writes.load_state(path, account)
            plan = state["plan"]
            plans.append(plan)
            if args.action not in ("usage", "verify") and any(overlaps(p, plan["remote"]) for p in affected(args)):
                raise session.Uncertain("此路径涉及未核实的上传，请用 storage.py verify 核实原文件，勿重发",
                                        phase="preflight", error_code="PENDING_OPERATION", **plan,
                                        uploaded=None, verified=False, verification="unverified")
        if args.action == "usage":
            yield None, plans
            return
        record = folder / (hashlib.sha256(args.remote.encode()).hexdigest() + ".json")
        yield record, plans


def complete(record, plans, result):
    """Only a successful read of the original bytes settles an uncertain upload."""
    for plan in plans:
        if plan["remote"] == result["remote"]:
            if any(plan[k] != result[k] for k in ("bytes", "sha256")):
                raise session.Uncertain("当前文件与原上传摘要不符，保留待核实记录", error_code="UPLOAD_MISMATCH",
                                        phase="verify", **plan, verified=False, uploaded=None)
            record.unlink()
            result.update(reconciled=True, uploaded=None, reused=None)
            return
