"""Short-lived local plans. All access is under the resource's existing account lock."""

import hashlib
import json
import os
import time

from . import writes
from .errors import Problem

LIFETIME = 600


def fingerprint(*values):
    return hashlib.sha256(json.dumps(values, sort_keys=True, ensure_ascii=True).encode()).hexdigest()


def caller():
    """Scope a plan to its task or terminal. Never authorize a write by process identity alone."""
    task = [os.environ.get(key) for key in ("BOTZONE_TASK_ID", "CODEX_THREAD_ID", "CODEX_SESSION_ID")]
    terminal = [os.environ.get(key) for key in ("WT_SESSION", "TERM_SESSION_ID", "TMUX_PANE", "SSH_TTY", "STY")]
    if os.name == "posix":
        terminal.append(os.uname().nodename)
        if not any(task):
            for fd in (2, 0, 1):
                try:
                    terminal.append(os.ttyname(fd))
                    break
                except OSError:
                    continue
    # Agent tasks can span short-lived shells. A terminal alone can be inherited
    # by several independent shells, so also bind ordinary CLI use to its launcher.
    return fingerprint(task, terminal, None if any(task) else os.getppid())


def local_path(path):
    return os.path.normcase(os.path.abspath(path))


def invalidate(path):
    """A write invalidates competing snapshots of this target, never its pending journal."""
    path.with_suffix(".pv").unlink(missing_ok=True)


def stable(plan):
    return {key: value for key, value in plan.items() if key not in ("confirmation", "expires_at", "request_id")}


class Preview:
    """The invocation selects the plan. Recomputing today's plan must never select a newer preview."""

    def __init__(self, path, account, action, *arguments):
        self.path = path.with_suffix(".pv")
        self.account = account
        self.owner = caller()
        self.request = fingerprint(writes.JOURNAL_FORMAT, action, *arguments)
        self.previous = None
        saved = writes.load_state(self.path, account, pending=False)
        now = time.time()
        self.rows = []
        if saved:
            for row in saved["plan"]["entries"]:
                if now < row["expires"] <= now + LIFETIME:
                    self.rows.append(row)

    def _save(self):
        if not self.rows:
            self.path.unlink(missing_ok=True)
            return
        plan = dict(account_id=self.account, entries=self.rows)
        writes.persist(self.path, dict(plan=plan, pending=False))

    def _mine(self, row):
        return row["owner"] == self.owner and row["request"] == self.request

    def begin(self, *, replace_all=False):
        # Revoke this caller's old confirmation even if the new preview fails.
        for row in self.rows.copy():
            if row["owner"] != self.owner:
                continue
            if replace_all or self._mine(row):
                self.previous = row
            if replace_all or self._mine(row) or row["plan"].get("confirmation_required"):
                self.rows.remove(row)
        self._save()

    def save(self, plan, *, compatible=None):
        if self.previous:
            old = self.previous["plan"]
            if compatible is None:
                changed = self._mine(self.previous) and stable(old) != stable(plan)
            else:
                changed = not compatible(old, plan)
            if changed:
                raise Problem("Content or remote state changed between previews. "
                              "The previous preview is invalid. Review and preview again.",
                              error_code="PREVIEW_CONFLICT")
        # A fresh recovery check can revoke the target after begin(). Do not
        # restore peer approvals from the earlier in-memory snapshot.
        if self.rows and not self.path.exists():
            self.rows.clear()
        self.rows.append(dict(owner=self.owner, request=self.request, plan=plan, expires=time.time() + LIFETIME))
        self._save()

    def check(self, plan, apply, confirmation=None, *, compatible=None):
        """Validate the remote file or tree under the same lock as the write."""
        if not apply:
            self.save(plan)
            return
        saved = stable(self.take(confirmation))
        if saved != plan and not (compatible and compatible(saved, plan)):
            raise Problem("The file, directory or target has changed. Preview again.", error_code="PREVIEW_MISMATCH")
        invalidate(self.path)

    def take(self, confirmation=None):
        matches = [row for row in self.rows if self._mine(row)]
        if len(matches) != 1:
            raise Problem("Preview this operation first. Verify the target in the same terminal or task.",
                          error_code="PREVIEW_REQUIRED")
        row, = matches
        plan = row["plan"]
        if time.time() >= row["expires"]:
            raise Problem("The preview has expired. Preview again.", error_code="PREVIEW_REQUIRED")
        if plan.get("confirmation") != confirmation:
            raise Problem("Check the confirmation code against the separately approved preview.",
                          error_code="CONFIRMATION_REQUIRED")
        self.rows.remove(row)
        self._save()
        return plan
