"""Interactive smoke check for trusted CrystaPly Amazons submissions."""

import queue
import re
import subprocess
import threading
import time
from contextlib import ExitStack, contextmanager

MARKER = ">>>BOTZONE_REQUEST_KEEP_RUNNING<<<"
FIRST = "-1 -1 -1 -1 -1 -1"


def initial_board():
    black = {(2, 0), (5, 0), (0, 2), (7, 2)}
    return [black, {(x, 7 - y) for x, y in black}, set()]


def play_move(board, seat, line):
    if not re.fullmatch(r"[0-7](?:[ \t]+[0-7]){5}", line.strip()):
        return False
    x, y, u, v, a, b = map(int, line.split())
    occupied = set.union(*board)

    def clear(start, end):
        dx, dy = end[0] - start[0], end[1] - start[1]
        n = max(abs(dx), abs(dy))
        if not n or (dx and dy and abs(dx) != abs(dy)):
            return False
        return all((start[0] + i * (dx // n), start[1] + i * (dy // n))
                   not in occupied for i in range(1, n + 1))

    if (x, y) not in board[seat] or not clear((x, y), (u, v)):
        return False
    occupied.remove((x, y))
    occupied.add((u, v))
    if not clear((u, v), (a, b)):
        return False
    board[seat].remove((x, y))
    board[seat].add((u, v))
    board[2].add((a, b))
    return True


@contextmanager
def session(command, root, timeout):
    # Keep stdin open. A batch test with EOF cannot check flushing or live reads.
    proc = subprocess.Popen(command, cwd=root, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    lines = queue.Queue(maxsize=4)

    def consume():
        while True:
            line = proc.stdout.readline(128)
            try:
                lines.put_nowait(line)
            except queue.Full:
                proc.kill()
                return
            if not line:
                return

    def receive(deadline):
        try:
            line = lines.get(timeout=max(0, deadline - time.monotonic()))
        except queue.Empty:
            raise ValueError("常驻进程超时，请检查逐手读入和刷新输出") from None
        if not line.endswith(b"\n"):
            raise ValueError("常驻进程中断或输出行不完整")
        return line.decode("ascii").rstrip("\r\n")

    def expect_quiet(delay):
        try:
            lines.get(timeout=delay)
        except queue.Empty:
            return
        raise ValueError("收到请求前已输出走法、重复输出或提前退出")

    def request(text):
        # Withhold the newest opponent move on restart to expose premature replies.
        prefix, _, last = text.rstrip("\n").rpartition("\n")
        if prefix.count("\n") > 0:
            proc.stdin.write((prefix + "\n").encode("ascii"))
            proc.stdin.flush()
            expect_quiet(0.10)
            text = last + "\n"
        expect_quiet(0)
        deadline = time.monotonic() + timeout
        proc.stdin.write(text.encode("ascii"))
        proc.stdin.flush()
        move = receive(deadline)
        if receive(deadline) != MARKER:
            raise ValueError("缺少长时运行标记")
        expect_quiet(0.03)
        return move

    reader = threading.Thread(target=consume, daemon=True)
    reader.start()
    try:
        yield request
        proc.stdin.close()
        proc.wait(timeout=timeout)
        reader.join(timeout)
        if proc.returncode != 0 or reader.is_alive() or lines.empty() or lines.get_nowait() != b"":
            raise ValueError("常驻进程在结束时异常或有额外输出")
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        reader.join()
        proc.stdout.close()
        proc.stdin.close()


def smoke_session(command, root, assets=None, timeout=5):
    board, history = initial_board(), []
    # Play two rounds, restart from the full history, then check another two.
    for restart in (False, True):
        with ExitStack() as stack:
            players = [stack.enter_context(session(command, root, timeout)) for _ in (0, 1)]
            for index in range(2):
                for seat, ask in enumerate(players):
                    prior = history if seat else [FIRST, *history]
                    text = [history[-1]] if index else [str(len(history) // 2 + 1), *prior]
                    if restart and not index:
                        # Both players must consume the very last history entry.
                        invalid = "\n".join([*text[:-1], FIRST]) + "\n"
                        bad = subprocess.run(command, cwd=root, input=invalid.encode("ascii"),
                                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout)
                        if bad.returncode == 0 or bad.stdout.strip():
                            raise ValueError("常驻程序未拒绝末手非法的重启历史")
                    move = ask("\n".join(text) + "\n")
                    if not play_move(board, seat, move):
                        raise ValueError("常驻进程输出非法走法")
                    history.append(move)
                if assets and not index:
                    # Only touch temporary copies created by compile_source.
                    for name, data in assets.items():
                        path = root / name
                        if (not path.resolve().is_relative_to(root.resolve())
                                or path.resolve() != root.resolve() / name or path.is_symlink()):
                            raise ValueError("测试目录中的资源路径异常")
                        path.unlink()
                        stack.callback(path.write_bytes, data)
    return history


def legal_finish(turns, scores):
    """Replay an entire standard 8x8 game, including the terminal no-moves test."""
    if not turns:
        return False
    board = initial_board()
    for i, turn in enumerate(turns):
        response = turn["response"]
        if isinstance(response, dict):
            keys = ("x0", "y0", "x1", "y1", "x2", "y2")
            if any(type(response.get(k)) is not int for k in keys):
                return False
            response = " ".join(str(response[k]) for k in keys)
        if (turn["seat"] != i % 2 or not isinstance(response, str)
                or not play_move(board, i % 2, response)):
            return False
    loser = len(turns) % 2
    if scores[loser] >= scores[1 - loser]:
        return False
    # Any empty adjacent square allows a queen move and an arrow back to its origin.
    occupied = set.union(*board)
    return not any((u, v) not in occupied and max(abs(x - u), abs(y - v)) == 1
                   for x, y in board[loser] for u in range(8) for v in range(8))
