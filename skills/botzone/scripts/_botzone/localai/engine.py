"""Run a trusted executable with Botzone stdin/stdout framing."""

import asyncio
import os
import subprocess

from .protocol import Conversation

MARKER = ">>>BOTZONE_REQUEST_KEEP_RUNNING<<<"
MAX_OUTPUT = 256 * 1024
TURN_TIMEOUT = 10


def executable(path):
    path = path.resolve(strict=True)
    if not path.is_file() or not os.access(path, os.X_OK):
        raise ValueError("请指定受信任的本地可执行文件")
    if os.name == "nt":
        with path.open("rb") as stream:
            if path.suffix.lower() != ".exe" or stream.read(2) != b"MZ":
                raise ValueError("请选择有效的 Windows 可执行文件")
    return path


class Engine:
    def __init__(self, path, game, protocol):
        self.path = path
        self.conversation = Conversation(game, protocol)
        self.process = None
        self.persistent = False

    async def close(self):
        proc = self.process
        if proc is not None:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
            proc.stdin.close()
            # Drain the bounded pipe even after a timeout or oversized output.
            await proc.stdout.read()
            await proc.wait()
            self.process = None

    async def decide(self, request):
        try:
            return await asyncio.wait_for(self._exchange(request), timeout=TURN_TIMEOUT)
        except asyncio.TimeoutError:
            raise ValueError("本地程序应答超时，请检查交互格式、换行和缓冲区刷新") from None
        except (OSError, UnicodeError, subprocess.SubprocessError):
            raise ValueError("本地程序启动或通信失败，请核对可执行文件和交互格式") from None

    async def _exchange(self, request):
        data = self.conversation.receive(request, continuing=self.persistent)
        if self.process is None:
            env = {k: v for k, v in os.environ.items() if not k.upper().startswith("BOTZONE_")}
            self.process = await asyncio.create_subprocess_exec(
                str(self.path), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL, env=env, limit=MAX_OUTPUT)
        proc = self.process
        if proc.returncode is not None:
            raise ValueError("常驻程序提前退出")
        proc.stdin.write(data.encode("utf8"))
        await proc.stdin.drain()
        lines = []
        size = 0
        while True:
            try:
                raw = await proc.stdout.readline()
            except ValueError:
                raise ValueError("本地程序单行输出过长") from None
            if not raw:
                if await proc.wait() or self.persistent:
                    raise ValueError("本地程序异常退出或未按约定保持运行")
                proc.stdin.close()
                self.process = None
                break
            size += len(raw)
            if size > MAX_OUTPUT:
                raise ValueError("本地程序单回合输出过长")
            line = raw.decode("utf8").rstrip("\r\n")
            if line == MARKER:
                if not raw.endswith(b"\n"):
                    raise ValueError("常驻标记必须独占一行并以换行结束")
                self.persistent = True
                break
            lines.append(line)
        return self.conversation.reply(lines, self.persistent)
