"""Offline CLI fixtures. Load only the entry point a test actually needs."""

import importlib.util
import sys
from contextlib import contextmanager
from email.message import Message
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/botzone/scripts"))
BOT = "a" * 24
GAME = "b" * 24
VER = "c" * 24
MID = "d" * 24


@contextmanager
def isolated_profile(folder):
    """Keep offline session files and profile detection independent of the host running the tests."""
    with patch("_botzone.session.location", return_value=folder / "session"), \
            patch("_botzone.session.profile_redirected", return_value=False):
        yield


def skill(name):
    path = ROOT / "skills/botzone/scripts" / (name + ".py")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def cli(module, *args):
    with patch.object(sys, "argv", ["script", *map(str, args)]):
        return module.main()


def item(n):
    from _botzone.catalog import Row
    return Row(bot_id=f"{n:024x}", copy_id=f"{n+100:024x}",
               cells=[str(n), "name", "author", "1000.2", "desc", "0"],
               props=[None, "name", "author", None, None, "version"])


def headers(ext="cpp17"):
    h = Message()
    h["Content-Disposition"] = "attachment; filename=" + VER + "." + ext
    h["Content-Type"] = "application/octet-stream"
    return h
