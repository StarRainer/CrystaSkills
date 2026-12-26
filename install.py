"""Install the standalone Botzone skill and preserve earlier split installations."""

import argparse
from pathlib import Path
from tempfile import mkdtemp

SOURCE = Path(__file__).resolve().parent / "skills" / "botzone"
LEGACY = ("ranking", "ladder", "matches", "localai", "history", "deploy")
COMMANDS = ("auth", "doctor", "storage", *LEGACY)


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
    yield SOURCE / "scripts" / "ladder.ps1"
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


def install(project, update):
    root = project.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Project root must be a directory")
    agents = local(root / ".agents")
    skills = local(agents / "skills")
    target = local(skills / "botzone")
    old = legacy_folders(skills)
    if old and not update:
        raise ValueError(f"Review the split Botzone installation in {skills}. "
                         "Use --update to back it up and install the single skill.")
    if old:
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
        if old:
            backups.mkdir(exist_ok=True)
            archive = local(Path(mkdtemp(prefix="bz-", dir=str(backups))))
            print(f"Backing up split installation to {archive}")
            for folder in old:
                saved = local(archive / folder.name)
                local(folder).rename(saved)
                moved.append((saved, folder))
        for dst, data in plan:
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
    except (OSError, ValueError):
        for saved, folder in reversed(moved):
            saved.rename(folder)
        raise
    print(f"Updated {len(plan)} file(s).")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--project", required=True, type=Path)
    cli.add_argument("--update", action="store_true",
                     help="Back up the old Botzone skill folders and replace differing files in the new skill")
    args = cli.parse_args()
    try:
        install(args.project, args.update)
    except (OSError, ValueError) as error:
        cli.error(str(error))
