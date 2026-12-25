"""Check skill metadata and run installed Botzone entry points without a login."""

import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ROOT / "skills"
BOTZONE = SKILLS / "botzone"
COMMANDS = {"auth", "doctor", "ranking", "ladder", "matches", "localai", "history", "deploy", "storage"}


def validate(folder):
    content = (folder / "SKILL.md").read_text(encoding="utf-8")
    header = re.match(r"\A---\n(.*?)\n---\n(.+)", content, re.DOTALL)
    if not header or not header[2].strip():
        raise ValueError(f"{folder.name} needs frontmatter and instructions")
    meta = yaml.safe_load(header[1])
    if not isinstance(meta, dict) or meta.get("name") != folder.name:
        raise ValueError(f"{folder.name} must match the frontmatter name")
    if len(folder.name) > 64 or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", folder.name):
        raise ValueError(f"Invalid skill name {folder.name}")
    if not isinstance(meta.get("description"), str) or not meta["description"].strip():
        raise ValueError(f"Missing description in {folder.name}")
    ui = folder / "agents" / "openai.yaml"
    if ui.exists() or folder == BOTZONE:
        interface = yaml.safe_load(ui.read_text(encoding="utf-8"))["interface"]
        for key in ("display_name", "short_description"):
            if not isinstance(interface.get(key), str) or not interface[key].strip():
                raise ValueError(f"Missing {key} in {ui}")
        if folder == BOTZONE:
            if not 25 <= len(interface["short_description"]) <= 64:
                raise ValueError(f"Expected 25–64 characters in short_description in {ui}")
            prompt = interface.get("default_prompt")
            if not isinstance(prompt, str) or not re.search(rf"\${folder.name}(?![a-z0-9-])", prompt):
                raise ValueError(f"Expected a default prompt invoking {folder.name} in {ui}")
        return interface["display_name"]


def check_links(installed):
    pending = [installed / "SKILL.md"]
    seen = set()
    while pending:
        doc = pending.pop()
        if doc in seen:
            continue
        seen.add(doc)
        content = doc.read_text(encoding="utf-8")
        if "$botzone-" in content or ".agents/skills/botzone-" in content:
            raise ValueError(f"Obsolete invocation in {doc}")
        for link in re.findall(r"\]\(([^)\s]+)\)", content):
            if link.startswith(("https://", "#")):
                continue
            target = (doc.parent / link.partition("#")[0]).resolve()
            if not target.is_relative_to(installed) or not target.is_file():
                raise ValueError(f"Invalid local link {link} in {doc}")
            if target.suffix == ".md":
                pending.append(target)
    missing = set(installed.rglob("*.md")) - seen
    if missing:
        raise ValueError(f"Unreachable Botzone references: {missing}")


def check_install(project):
    cmd = [sys.executable, "-B", str(ROOT / "install.py"), "--project", str(project)]
    subprocess.run(cmd, check=True, cwd=project)
    skills = (project / ".agents" / "skills").resolve()
    installed = skills / "botzone"
    if list(skills.rglob("SKILL.md")) != [installed / "SKILL.md"]:
        raise ValueError("Expected only the Botzone entry point")
    if list(SKILLS.glob("botzone-*")) or (SKILLS / "_botzone").exists():
        raise ValueError("Old Botzone directories remain in the source tree")
    for expected in BOTZONE.rglob("*"):
        if expected.is_file() and expected.suffix in {".py", ".md", ".yaml", ".ps1"}:
            actual = installed / expected.relative_to(BOTZONE)
            if actual.read_bytes() != expected.read_bytes():
                raise ValueError(f"Incorrect installed file {actual}")
    check_links(installed)
    entry = (installed / "SKILL.md").read_text(encoding="utf-8")
    for name in sorted(COMMANDS):
        if f"](references/{name}.md)" not in entry:
            raise ValueError(f"Missing route to {name}")
        script = installed / "scripts" / (name + ".py")
        subprocess.run([sys.executable, "-I", "-B", str(script), "--help"], cwd=project,
                       check=True, stdout=subprocess.DEVNULL, timeout=15)
    before = {path: path.stat().st_mtime_ns for path in installed.rglob("*") if path.is_file()}
    subprocess.run(cmd, check=True, cwd=project)
    after = {path: path.stat().st_mtime_ns for path in installed.rglob("*") if path.is_file()}
    if before != after:
        raise ValueError("Repeating the install changed an installed file")


if __name__ == "__main__":
    names = set()
    for folder in sorted(SKILLS.iterdir()):
        if folder.is_dir() and not folder.name.startswith(("_", ".")):
            name = validate(folder)
            if name and name in names:
                raise ValueError(f"Duplicate display name {name}")
            names.add(name)
    with TemporaryDirectory() as tmp:
        check_install(Path(tmp))
