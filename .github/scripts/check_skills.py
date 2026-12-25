"""Check skill metadata and run installed Botzone entry points without a login."""

import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ROOT / "skills"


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
    if ui.exists() or folder.name.startswith("botzone-"):
        interface = yaml.safe_load(ui.read_text(encoding="utf-8"))["interface"]
        for key in ("display_name", "short_description"):
            if not isinstance(interface.get(key), str) or not interface[key].strip():
                raise ValueError(f"Missing {key} in {ui}")
        if folder.name.startswith("botzone-"):
            if not 25 <= len(interface["short_description"]) <= 64:
                raise ValueError(f"Expected 25–64 characters in short_description in {ui}")
            prompt = interface.get("default_prompt")
            if not isinstance(prompt, str) or not re.search(rf"\${folder.name}(?![a-z0-9-])", prompt):
                raise ValueError(f"Expected a default prompt invoking {folder.name} in {ui}")
        return interface["display_name"]


def check_links(installed):
    for doc in installed.rglob("*.md"):
        for link in re.findall(r"\]\(([^)\s]+)\)", doc.read_text(encoding="utf-8")):
            if link.startswith(("https://", "#")):
                continue
            target = (doc.parent / link.partition("#")[0]).resolve()
            if not target.is_relative_to(installed.resolve()) or not target.is_file():
                raise ValueError(f"Invalid local link {link} in {doc}")


def check_install(project):
    cmd = [sys.executable, "-B", str(ROOT / "install.py"), "--project", str(project)]
    subprocess.run(cmd, check=True, cwd=project)
    installed = project / ".agents" / "skills"
    folders = sorted(SKILLS.glob("botzone-*"))
    if not folders:
        raise ValueError("No Botzone skills found")
    for folder in [SKILLS / "_botzone", *folders]:
        for expected in folder.rglob("*"):
            if expected.is_file() and expected.suffix in {".py", ".md", ".yaml"}:
                actual = installed / expected.relative_to(SKILLS)
                if actual.read_bytes() != expected.read_bytes():
                    raise ValueError(f"Incorrect installed file {actual}")
    check_links(installed)
    for folder in folders:
        command = folder.name.removeprefix("botzone-") + ".py"
        script = installed / folder.name / "scripts" / command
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
