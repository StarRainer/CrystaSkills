"""Run one installed CLI against the isolated synthetic replacement site, with sockets disabled."""

import json
import os
import runpy
import sys
from pathlib import Path
from unittest.mock import patch

from bot_site import ReplacementSite


def main():
    root = Path.cwd().resolve()
    work = root / ".offline"
    if not work.is_dir():
        raise RuntimeError("Missing isolated test environment")
    script = Path(sys.argv[1]).resolve()
    if script.parent != root / ".agents/skills/botzone/scripts" or script.name not in {
            "auth.py", "bot.py", "storage.py", "ladder.py"}:
        raise ValueError("Expected an installed test entry point")
    sys.argv = sys.argv[1:]
    os.environ.update(BOTZONE_COOKIE="offline=demo", LOCALAPPDATA=str(work), USERPROFILE=str(work), HOME=str(work))
    sys.path.insert(0, str(script.parent))
    site = ReplacementSite()
    path = work / "fixture.json"
    if path.exists():
        saved = json.loads(path.read_text(encoding="utf8"))
        saved["source"] = bytes.fromhex(saved["source"])
        vars(site).update(saved)
    with patch("socket.socket.connect", side_effect=AssertionError("offline only")), \
            patch("urllib.request.OpenerDirector.open", side_effect=site.open), patch("time.sleep"), \
            patch("_botzone.session.location", return_value=work / "session"), \
            patch("_botzone.ladder_state.temporary_profile", return_value=False):
        try:
            runpy.run_path(str(script), run_name="__main__")
        finally:
            data = dict(vars(site), source=site.source.hex())
            path.write_text(json.dumps(data), encoding="utf8")


if __name__ == "__main__":
    main()
