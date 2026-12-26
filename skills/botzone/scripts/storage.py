"""Work with individual Botzone account files without a project or release manifest."""

import argparse
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _botzone import previews, run, storage, storage_ops, storage_state, writes
from _botzone.downloads import save_new
from _botzone.storage import metadata
from _botzone.errors import Problem, error_info
from _botzone.forms import Rejected
from _botzone.session import Session, Uncertain
from _botzone.writes import apply_option


def arguments():
    parser = argparse.ArgumentParser(description="Manage Botzone account storage. All remote changes default to a preview.")
    commands = parser.add_subparsers(dest="action", required=True)
    for action, help_text in (
        ("usage", "Show storage capacity and available space"),
        ("list", "List directory contents"),
        ("mkdir", "Create a directory and any missing parents"),
        ("upload", "Upload a local file and verify the remote contents"),
        ("download", "Download a remote file to a new local file"),
        ("verify", "Compare the size and SHA-256 of local and remote files"),
        ("copy", "Copy a remote file or directory to a new path"),
        ("move", "Move a remote file or directory to a new path"),
        ("rename", "Rename an item in its current directory"),
        ("delete", "Delete a remote file or directory. Preview and confirm nonempty directories separately."),
    ):
        cmd = commands.add_parser(action, help=help_text, description=help_text, allow_abbrev=False)
        if action == "list":
            cmd.add_argument("remote", nargs="?", default="", help="Omit to list the storage root")
        if action in ("upload", "verify"):
            cmd.add_argument("local", type=Path, help="Local file")
        if action not in ("usage", "list"):
            cmd.add_argument("remote", type=storage.remote_path, help="Path relative to the storage root")
        if action == "download":
            cmd.add_argument("out", type=Path, help="New output file. Existing files are never overwritten.")
        elif action in ("move", "copy", "rename"):
            cmd.add_argument("target", type=storage.remote_path,
                             help="New name in the same directory" if action == "rename"
                             else "Full destination path including the new name")
        elif action == "delete":
            cmd.add_argument("confirmation", nargs="?", help="Confirmation code from the nonempty directory preview")
        if action in ("mkdir", "upload", "move", "copy", "rename", "delete"):
            apply_option(cmd)
    args = parser.parse_args()
    if args.action == "delete" and args.confirmation and not args.apply:
        parser.error("Use a confirmation code only for an authorized deletion with --apply ACCOUNT_ID.")
    return args


def matches(local, info):
    if local.stat().st_size != info["bytes"]:
        return False
    digest = hashlib.sha256()
    with local.open("rb") as stream:
        for chunk in iter(lambda: stream.read(storage.CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest() == info["sha256"]


def mkdir(client, remote, apply, slot):
    _, _, missing = storage.directory_plan(client, remote)
    slot.check(dict(remote=remote, new_directories=missing), apply)
    if apply and missing:
        storage.create_directories(client, missing)
        storage.listing(client, remote)
    return dict(remote=remote, new_directories=missing, dry_run=not apply)


def shared_parents(previous, current):
    """A sibling upload may have created a prefix of the approved parent directories."""
    missing = current["new_directories"]
    approved = previous.get("new_directories")
    return (isinstance(approved, list) and dict(previous, new_directories=missing) == current
            and (not missing or missing == approved[-len(missing):]))


def upload(client, local, remote, apply, account, record, slot):
    directory, _, name = remote.rpartition("/")
    root, entries, missing = storage.directory_plan(client, directory)
    if entries.get(name) == "folder":
        raise ValueError("The upload destination is a directory. Specify the full file path.")
    if name in entries:
        info = metadata(storage.file_bytes(client, remote, root["capacity"]))
        if not matches(local, info):
            raise ValueError("A remote file with the same name has different contents. Overwriting is not allowed.")
        plan = dict(remote=remote, reused=True, new_directories=[], **info)
        slot.check(plan, apply)
        return dict(plan, bytes_required=0, uploaded=False, dry_run=not apply,
                    verified=True, verification="remote_sha256")

    size = local.stat().st_size
    if size > root["available_bytes"]:
        raise ValueError("Insufficient storage space. No files will be deleted automatically.")
    with local.open("rb") as stream:
        data = stream.read(size + 1)
    if len(data) != size:
        raise ValueError("The local file size changed during reading. Preview again.")
    info = metadata(data)
    plan = dict(remote=remote, reused=False, new_directories=missing, **info)
    slot.check(plan, apply, compatible=shared_parents)
    if apply:
        journal = dict(action="upload", account_id=account, remote=remote, **info)
        stage = "mkdir"
        try:
            storage.create_directories(client, missing)
            stage = "preflight"
            storage.check_destination(client, directory, name, size)
            stage = "record"
            writes.save_pending(record, journal)
            stage = "upload"
            storage.send_file(client, directory, name, data)
            del data
            stage = "verify"
            if metadata(storage.file_bytes(client, remote, size)) != info:
                raise Problem("The digest of the downloaded file does not match.", error_code="UPLOAD_MISMATCH")
            record.unlink()
        except Rejected as exc:
            if stage == "upload":
                record.unlink()
            exc.details.update(**journal, phase=stage, dry_run=False, uploaded=False, reused=False,
                               verified=False, verification="unverified")
            raise
        except (OSError, ValueError) as exc:
            if stage == "record":
                raise Problem("Could not safely save the pending record. No file was sent. "
                              "Check the user environment and directory permissions.",
                              phase=stage, error_code="LOCAL_IO", dry_run=False, uploaded=False, reused=False,
                              verified=False, verification="unverified", **journal) from None
            if stage == "preflight":
                details = error_info(exc) if isinstance(exc, Problem) else {"error_code": "DESTINATION_CHANGED"}
                raise Problem("No file was sent. Check the directory and destination file.",
                              phase=stage, dry_run=False, uploaded=False,
                              reused=False, verified=False, verification="unverified", **journal, **details) from None
            raise Uncertain("Upload or verification is unconfirmed. Check the directory and file digest. Do not resubmit.",
                            phase=stage, **journal, **error_info(exc), dry_run=False,
                            uploaded=False if stage == "mkdir" else None, reused=None, verified=False,
                            verification="unverified", next_command=["storage.py", "verify", str(local), remote]) from None
    return dict(plan, bytes_required=size, uploaded=apply, dry_run=not apply, verified=apply,
                verification="remote_sha256" if apply else "local_only")


def read_file(client, args):
    directory, _, name = args.remote.rpartition("/")
    listing = storage.listing(client, directory)
    if listing["entries"].get(name) != "file":
        raise ValueError("Remote file not found or the target is a directory.")
    data = storage.file_bytes(client, args.remote, listing["capacity"], download=args.action == "download")
    info = metadata(data)
    if args.action == "verify":
        if not matches(args.local, info):
            raise ValueError("Local and remote file size or SHA-256 mismatch.")
        return dict(remote=args.remote, **info, verified=True, verification="remote_sha256")
    save_new(args.out, data)
    return dict(remote=args.remote, **info, out=str(args.out), verified=False, verification="download_digest")


def main():
    args = arguments()
    if args.action in ("upload", "verify") and (args.local.is_symlink() or not args.local.is_file()):
        raise ValueError("Specify a regular local file. Links are not allowed.")
    if args.action == "download" and (args.out.exists() or args.out.is_symlink()):
        raise ValueError("The download destination already exists. Specify a new file.")
    client = Session()
    account = getattr(args, "apply", None)
    apply = account is not None
    if not apply:
        account = client.identity()["account_id"]
    with storage_state.locked(client, args, account) as (record, plans):
        return execute(client, args, account, apply, record, plans)


def execute(client, args, account, apply, record, plans):
    if args.action in ("mkdir", "upload", "copy", "move", "rename", "delete"):
        source = previews.local_path(args.local) if args.action == "upload" else None
        slot = previews.Preview(record, account, args.action, args.remote, getattr(args, "target", None), source)
        if not apply:
            slot.begin()
    if args.action in ("usage", "list"):
        result = storage.listing(client, getattr(args, "remote", ""))
        if args.action == "usage":
            result.pop("entries")
            result["pending_uploads"] = plans
    elif args.action == "mkdir":
        result = mkdir(client, args.remote, apply, slot)
    elif args.action == "upload":
        result = upload(client, args.local, args.remote, apply, account, record, slot)
    elif args.action in ("download", "verify"):
        result = read_file(client, args)
        if args.action == "verify":
            storage_state.complete(record, plans, result)
    elif args.action == "delete":
        result = storage_ops.delete(client, args.remote, slot, apply, args.confirmation)
    else:
        result = storage_ops.transfer(client, args.action, args.remote, args.target, apply, slot)
    result.setdefault("dry_run", False)
    if args.action in ("mkdir", "delete", "copy", "move", "rename"):
        result.setdefault("verified", apply)
        result["verification"] = ("tree" if apply else "plan")
    return dict(action=args.action, account_id=account, **result)


if __name__ == "__main__":
    sys.exit(run(main))
