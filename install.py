"""Install the standalone Botzone skill and preserve earlier split installations."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp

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


def replace_files(agents, plan):
    """Keep previous shared modules usable if a later file fails to install."""
    with TemporaryDirectory(dir=agents) as tmp:
        changed = []
        try:
            for index, (dst, data) in enumerate(plan):
                dst.parent.mkdir(parents=True, exist_ok=True)
                previous = Path(tmp) / str(index) if dst.exists() else None
                if previous is not None:
                    dst.rename(previous)
                changed.append((dst, previous))
                dst.write_bytes(data)
        except (OSError, ValueError):
            for dst, previous in reversed(changed):
                if previous is None:
                    dst.unlink(missing_ok=True)
                else:
                    previous.replace(dst)
            raise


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

    moved = []
    try:
        if old or retired:
            backups.mkdir(exist_ok=True)
            archive = local(Path(mkdtemp(prefix="bz-", dir=str(backups))))
            print(f"Backing up previous Botzone files to {archive}")
            for entry in old + retired:
                saved = local(archive / entry.relative_to(skills))
                saved.parent.mkdir(parents=True, exist_ok=True)
                local(entry).rename(saved)
                moved.append((saved, entry))
        if plan:
            agents.mkdir(exist_ok=True)
            replace_files(agents, plan)
    except (OSError, ValueError):
        for saved, folder in reversed(moved):
            saved.rename(folder)
        raise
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
