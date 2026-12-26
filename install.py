"""Install the current Botzone skill as one self-contained directory."""

import argparse
import sys
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp

if sys.version_info < (3, 12):
    raise SystemExit("CrystaSkills requires Python 3.12 or newer.")

SOURCE = Path(__file__).resolve().parent / "skills" / "botzone"


def local(path):
    if path.is_symlink() or path.is_junction() or path.resolve() != path:
        raise ValueError(f"Refusing a linked path {path}")
    return path


def tree(folder):
    # iterdir propagates unreadable directories. An incomplete scan must never authorize replacement.
    for path in folder.iterdir():
        if path.name == "__pycache__":
            continue
        if local(path).is_dir():
            yield from tree(path)
        elif path.name != ".DS_Store":
            yield path


def package():
    files = [SOURCE / "SKILL.md", SOURCE / "agents/openai.yaml"]
    files.extend(p for p in tree(local(SOURCE / "references")) if p.suffix == ".md")
    files.extend(p for p in tree(local(SOURCE / "scripts")) if p.suffix == ".py")
    return {path.relative_to(SOURCE).as_posix(): local(path).read_bytes() for path in files}


def matches(target, files):
    # Compare exact spellings even on case-insensitive volumes.
    paths = {p.relative_to(target).as_posix() for p in tree(target)}
    return paths == files.keys() and all((target / name).read_bytes() == data for name, data in files.items())


def install(project, update):
    root = project.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Project root must be a directory")
    agents = local(root / ".agents")
    skills = local(agents / "skills")
    target = local(skills / "botzone")
    files = package()
    if target.exists():
        if not target.is_dir():
            raise ValueError(f"Expected a directory at {target}")
        if matches(target, files):
            print("Botzone is up to date.")
            return
        if not update:
            raise ValueError(f"Review {target} before reinstalling with --update")

    skills.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=agents) as tmp:
        staged = Path(tmp) / "botzone"
        for name, data in files.items():
            dst = staged / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)

        # Never put the user's only copy inside the temporary staging directory.
        backup = None
        if update and target.exists():
            backups = local(agents / "backups")
            backups.mkdir(exist_ok=True)
            backup = Path(mkdtemp(prefix="bz-", dir=backups)) / "botzone"
            print(f"Backing up {target} to {backup}", flush=True)
        try:
            if backup:
                target.rename(backup)
            staged.rename(target)
        except BaseException:
            if backup and backup.exists() and not target.exists():
                backup.rename(target)
            raise
    print(f"Installed {len(files)} Botzone files.")


if __name__ == "__main__":
    # A redirected console may not be able to encode every character in a backup path.
    sys.stdout.reconfigure(errors="backslashreplace")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--project", required=True, type=Path)
    cli.add_argument("--update", action="store_true", help="Back up and replace the entire Botzone directory")
    args = cli.parse_args()
    try:
        install(args.project, args.update)
    except OSError as error:
        if isinstance(error, FileNotFoundError):
            reason = "File or directory not found"
        elif isinstance(error, PermissionError):
            reason = "Permission denied"
        else:
            reason = "Could not access installation files"
        if error.errno is not None:
            reason += f" (errno {error.errno})"
        cli.error(f"{reason} at {error.filename or args.project}")
    except ValueError as error:
        cli.error(str(error))
