"""Install the standalone Botzone skill and preserve earlier split installations."""

import argparse
import sys
from contextlib import ExitStack, contextmanager
from pathlib import Path
from shutil import rmtree
from tempfile import mkdtemp

SOURCE = Path(__file__).resolve().parent / "skills" / "botzone"
LEGACY = ("ranking", "ladder", "matches", "localai", "history", "deploy")
COMMANDS = ("auth", "profile", "game", "storage", "ladder", "matches", "localai", "bot")
RETIRED = ("scripts/history.py", "scripts/deploy.py", "references/history.md",
           "references/deploy.md", "references/publish.md", "scripts/ranking.py",
           "scripts/doctor.py", "scripts/ladder.ps1", "references/ranking.md", "references/doctor.md",
           "scripts/_botzone/report.py", "scripts/_botzone/series.py", "scripts/_botzone/ladder.py")


def local(path):
    if path.is_symlink() or path.resolve() != path:
        raise ValueError(f"Refusing a linked path {path}")
    return path


def legacy_folders(skills):
    folders = []
    for name in LEGACY:
        folder = local(skills / f"botzone-{name}")
        if not folder.exists():
            continue
        entry = local(folder / "SKILL.md")
        script = local(folder / "scripts" / f"{name}.py")
        header = entry.read_text(encoding="utf-8").split("---", 2) if entry.is_file() else []
        if (not script.is_file() or len(header) != 3 or header[0].strip()
                or f"name: {folder.name}" not in header[1].splitlines()):
            raise ValueError(f"Unrecognized skill at {folder}. Review it before updating.")
        folders.append(folder)
    if folders:
        shared = local(skills / "_botzone")
        if shared.exists():
            if not all(local(shared / file).is_file() for file in ("__init__.py", "catalog.py")):
                raise ValueError(f"Unrecognized shared directory {shared}")
            folders.append(shared)
    return folders


def source_files():
    yield SOURCE / "agents" / "openai.yaml"
    for name in COMMANDS:
        yield SOURCE / "references" / (name + ".md")
        yield SOURCE / "scripts" / (name + ".py")
    for doc in sorted((SOURCE / "references").glob("*.md")):
        if doc.stem not in COMMANDS:
            yield doc
    shared = SOURCE / "scripts" / "_botzone"
    yield from sorted(shared.glob("*.py"))
    yield from sorted((shared / "localai").glob("*.py"))
    # Make the skill discoverable only after its resources have been installed.
    yield SOURCE / "SKILL.md"


def restore(saved, original):
    # Register this before moving the original, including the interrupt window
    # between a successful filesystem operation and the next Python statement.
    if saved.exists():
        saved.replace(original)


@contextmanager
def replacement_backups(agents):
    # A locked destination can prevent rollback. Preserve the original paths
    # under a separate directory until every previous file is safe.
    tmp = Path(mkdtemp(prefix="bz-recovery-", dir=str(agents)))
    try:
        yield tmp
    except BaseException:
        if any(p.is_file() for p in tmp.rglob("*")):
            print(f"Rollback incomplete. Recover previous files from {tmp}", file=sys.stderr)
        else:
            rmtree(tmp)
        raise
    else:
        rmtree(tmp)


def replace_files(tmp, plan, rollback):
    for dst, data in plan:
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            previous = tmp / dst.relative_to(tmp.parent)
            previous.parent.mkdir(parents=True, exist_ok=True)
            rollback.callback(restore, previous, dst)
            dst.rename(previous)
        else:
            rollback.callback(dst.unlink, missing_ok=True)
        dst.write_bytes(data)


def install(project, update):
    root = project.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Project root must be a directory")
    agents = local(root / ".agents")
    skills = local(agents / "skills")
    target = local(skills / "botzone")
    old = legacy_folders(skills)
    retired = [path for path in (local(target / rel) for rel in RETIRED) if path.exists()]
    if any(not file.is_file() for file in retired):
        raise ValueError(f"Unexpected Botzone files under {target}")
    if (old or retired) and not update:
        raise ValueError(f"Review the earlier Botzone installation in {skills}. "
                         "Use --update to back it up and install the single skill.")
    if old or retired:
        backups = local(agents / "backups")
        if backups.exists() and not backups.is_dir():
            raise ValueError(f"Backup path is not a directory: {backups}")

    plan = []
    for src in source_files():
        data = local(src).read_bytes()
        dst = local(target / src.relative_to(SOURCE))
        if dst.exists():
            if data == dst.read_bytes():
                continue
            if not update:
                raise ValueError(f"{dst} differs. Review before rerunning with --update")
        plan.append((dst, data))

    if old or retired or plan:
        agents.mkdir(exist_ok=True)
        # Roll back both migration and replacements before temporary copies disappear.
        with replacement_backups(agents) as tmp, ExitStack() as rollback:
            if old or retired:
                backups.mkdir(exist_ok=True)
                archive = local(Path(mkdtemp(prefix="bz-", dir=str(backups))))
                print(f"Backing up previous Botzone files to {archive}")
                for entry in old + retired:
                    saved = local(archive / entry.relative_to(skills))
                    saved.parent.mkdir(parents=True, exist_ok=True)
                    rollback.callback(restore, saved, entry)
                    local(entry).rename(saved)
            replace_files(tmp, plan, rollback)
            rollback.pop_all()
    print(f"Updated {len(plan)} file(s).")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--project", required=True, type=Path)
    cli.add_argument("--update", action="store_true",
                     help="Back up old Botzone folders and retired commands and replace differing files in the new skill")
    args = cli.parse_args()
    try:
        install(args.project, args.update)
    except (OSError, ValueError) as error:
        cli.error(str(error))
