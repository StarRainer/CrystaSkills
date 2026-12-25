"""Copy only the Botzone skill set into a project's .agents/skills folder."""

import argparse
from pathlib import Path

SOURCE = Path(__file__).resolve().parent / "skills"
FOLDERS = ("_botzone", "botzone-ranking", "botzone-history", "botzone-matches", "botzone-deploy",
           "botzone-localai", "botzone-ladder")


def install(project, update):
    root = project.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Project root must be a directory")
    plan = []
    for folder in FOLDERS:
        for src in sorted((SOURCE / folder).rglob("*")):
            reference = src.suffix == ".md" and (src.parent == SOURCE / folder / "references"
                                                 or src == SOURCE / "_botzone" / "usage.md")
            if not reference and src.name not in ("SKILL.md", "openai.yaml") and src.suffix != ".py":
                continue
            if not src.is_file() or src.is_symlink():
                raise ValueError(f"Unexpected skill source {src}")
            dst = root / ".agents" / "skills" / src.relative_to(SOURCE)
            if dst.resolve() != dst:
                raise ValueError(f"Refusing a linked destination {dst}")
            data = src.read_bytes()
            if dst.exists():
                if data == dst.read_bytes():
                    continue
                if not update:
                    raise ValueError(f"{dst} differs. Review before rerunning with --update")
            plan.append((dst, data))
    for dst, data in plan:
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
        print(dst.relative_to(root))
    print(f"Updated {len(plan)} file(s).")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--project", required=True, type=Path)
    cli.add_argument("--update", action="store_true", help="Replace differing files in this skill set")
    args = cli.parse_args()
    try:
        install(args.project, args.update)
    except (OSError, ValueError) as error:
        cli.error(str(error))
