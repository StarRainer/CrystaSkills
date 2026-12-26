"""Publish a complete download without ever overwriting another file."""

import os
from pathlib import Path
from tempfile import NamedTemporaryFile


def save_new(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = path.parent.resolve(strict=True) / path.name
    # Stage on the same volume. The temporary file is private from creation.
    temp = NamedTemporaryFile(dir=target.parent, delete=False)
    try:
        with temp:
            temp.write(data)
            temp.flush()
            os.fsync(temp.fileno())
        if os.name == "nt":
            os.rename(temp.name, target)
        else:
            os.link(temp.name, target)
    finally:
        Path(temp.name).unlink(missing_ok=True)
    return str(target)
