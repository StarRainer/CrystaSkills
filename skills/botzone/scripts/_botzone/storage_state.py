"""Serialize account storage mutations and keep evidence for an interrupted upload."""

import hashlib
from contextlib import contextmanager

from . import session, writes
from .storage import remote_path


def upload_key(remote):
    return hashlib.sha256(remote.encode()).hexdigest()[:32]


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
def locked(client, args, account):
    if args.action in ("list", "download"):
        yield None, []
        return
    folder = session.account_directory("storage", account)
    with writes.exclusive(folder):
        if getattr(args, "apply", None):
            client.require(account)
        plans = []
        record = None
        for path in writes.journal_paths(folder):
            state = writes.load_state(path, account)
            plan = state["plan"]
            if (plan.keys() != {"action", "account_id", "remote", "bytes", "sha256"}
                    or plan.get("action") != "upload" or not writes.has_digest(plan)
                    or not isinstance(plan.get("remote"), str) or path.stem != upload_key(plan["remote"])):
                raise writes.invalid_pending()
            try:
                remote_path(plan["remote"])
            except ValueError:
                raise writes.invalid_pending() from None
            plans.append(plan)
            if plan["remote"] == getattr(args, "remote", None):
                if record is not None:
                    raise ValueError("同一文件存在多项待核实上传，请人工核实")
                record = path
            if args.action not in ("usage", "verify") and any(overlaps(p, plan["remote"]) for p in affected(args)):
                raise session.Uncertain("此路径涉及未核实的上传，请用 storage.py verify 核实原文件，勿重发",
                                        phase="preflight", error_code="PENDING_OPERATION", **plan,
                                        uploaded=None, verified=False, verification="unverified")
        if args.action == "usage":
            yield None, plans
            return
        if record is None and args.action != "verify":
            # Keep the path short on Windows. Always check the full target before reusing a record.
            key = upload_key(args.remote)
            record = folder / (key + ".json")
            if record.exists() or record.is_symlink():
                raise ValueError("本地存储记录冲突，请人工核实")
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
