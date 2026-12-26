"""Run a trusted executable with Botzone stdin/stdout framing."""

import asyncio
import os
import signal
import subprocess
import sys

from .protocol import Conversation

if os.name == "nt":
    from . import winjob

MARKER = ">>>BOTZONE_REQUEST_KEEP_RUNNING<<<"
MAX_OUTPUT = 256 * 1024
TURN_TIMEOUT = 10


def executable(path):
    path = path.resolve(strict=True)
    if not path.is_file() or not os.access(path, os.X_OK):
        raise ValueError("Specify a trusted local executable.")
    with path.open("rb") as stream:
        header = stream.readline(512)
    if os.name == "nt":
        if path.suffix.lower() != ".exe" or not header.startswith(b"MZ"):
            raise ValueError("Select a valid Windows executable.")
    elif header.startswith(b"#!"):
        # The kernel executes the interpreter directly. A CRLF shebang fails on Linux.
        interpreter = header[2:].split()
        if not interpreter or b"\r" in header or not os.access(interpreter[0], os.X_OK):
            raise ValueError("Check the script's interpreter line and use LF line endings.")
    elif sys.platform == "darwin":
        # Native Mach-O and universal binaries, including swapped byte order.
        magic = header[:4]
        if not {magic, magic[::-1]} & {bytes.fromhex(m) for m in ("feedface", "feedfacf", "cafebabe", "cafebabf")}:
            raise ValueError("Select a macOS executable or a script with a shebang.")
    elif sys.platform.startswith("linux") and not header.startswith(b"\x7fELF"):
        raise ValueError("Select a Linux executable or a script with a shebang.")
    return path


class Engine:
    def __init__(self, path, game, protocol):
        self.path = path
        self.conversation = Conversation(game, protocol)
        self.process = None
        self.job = None
        self.persistent = False

    async def close(self):
        proc = self.process
        if proc is None:
            return
        self.process = None
        proc.stdin.close()
        try:
            if os.name == "posix":
                # A wrapper can exit first, leaving a worker holding the stdout pipe.
                os.killpg(proc.pid, signal.SIGKILL)
            elif self.job is not None:
                job, self.job = self.job, None
                winjob.terminate(job)
            elif proc.returncode is None:
                proc.kill()
        except ProcessLookupError:
            pass
        # Never wait indefinitely for EOF or retain unbounded output during shutdown.
        try:
            async with asyncio.timeout(2):
                while await proc.stdout.read(65536):
                    await asyncio.sleep(0)
                await proc.wait()
        except (TimeoutError, BrokenPipeError, ConnectionResetError):
            pass

    async def decide(self, request):
        try:
            return await asyncio.wait_for(self._exchange(request), timeout=TURN_TIMEOUT)
        except asyncio.TimeoutError:
            raise ValueError("The local engine timed out. Check the protocol, line endings and output flushing.") from None
        except (OSError, UnicodeError, subprocess.SubprocessError):
            raise ValueError("Could not start or communicate with the local engine. "
                             "Check the executable and protocol.") from None

    async def _exchange(self, request):
        data = self.conversation.receive(request, continuing=self.persistent)
        if self.process is None:
            env = {k: v for k, v in os.environ.items() if not k.upper().startswith("BOTZONE_")}
            command = [str(self.path)]
            if os.name == "nt":
                command = [sys.executable, "-I", "-S", "-B", winjob.__file__, *command]
            self.process = await asyncio.create_subprocess_exec(
                *command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL, env=env, limit=MAX_OUTPUT,
                start_new_session=os.name == "posix")
            if os.name == "nt":
                self.job = winjob.attach(self.process.pid)
                self.process.stdin.write(b"+")
        proc = self.process
        if proc.returncode is not None:
            raise ValueError("The persistent engine exited early.")
        proc.stdin.write(data.encode("utf8"))
        await proc.stdin.drain()
        lines = []
        size = 0
        while True:
            try:
                raw = await proc.stdout.readline()
            except ValueError:
                raise ValueError("The engine output line is too long.") from None
            if not raw:
                if await proc.wait() or self.persistent:
                    raise ValueError("The engine exited abnormally or failed to stay running.")
                await self.close()
                break
            size += len(raw)
            if size > MAX_OUTPUT:
                raise ValueError("The engine produced too much output for one turn.")
            line = raw.decode("utf8").rstrip("\r\n")
            if line == MARKER:
                if not raw.endswith(b"\n"):
                    raise ValueError("The keep-running marker must be on its own line and end with a newline.")
                self.persistent = True
                break
            lines.append(line)
        return self.conversation.reply(lines, self.persistent)
