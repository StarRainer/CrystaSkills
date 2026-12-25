"""Prepare, verify, and record Botzone artifacts. All operations are local."""

import argparse
import hashlib
import json
import math
import os
import re
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from _botzone import object_id, run, timestamp

LIMIT = 4 * 1024 * 1024
SUFFIX = {"rs": ".rs", "cpp17": ".cpp", "cpp17a": ".cpp", "py36": ".py"}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_source(path):
    with path.open("rb") as stream:
        data = stream.read(LIMIT + 1)
    if not data.strip() or len(data) > LIMIT or b"\0" in data:
        raise ValueError("源码为空、包含二进制数据或超过 4 MiB")
    data.decode("utf-8-sig")
    return data


def flatten(root, crate, filename, inputs):
    """Inline the current CrystaPly layout. Reject unhandled external modules."""
    src = root / crate / "src"
    origin = src / filename
    if not origin.resolve().is_relative_to(root) or origin in inputs:
        raise ValueError("模块位于项目外或被重复引用")
    raw = read_source(origin)
    inputs[origin] = digest(raw)
    text = raw.decode("utf-8-sig").replace("\r\n", "\n")
    text = re.sub(r"(?m)^//!", "//", text)
    text = re.sub(r"(?m)^((?:pub )?use )crystaply_", r"\1crate::crystaply_", text)
    if crate == "games/amazons":
        text = re.sub(r"(?m)^use crate::(?!crystaply_)", "use crate::crystaply_amazons::", text)
    text = re.sub(r"(?m)^pub use (game|board)::", r"pub use self::\1::", text)

    def child(match):
        visibility, name = match.groups()
        body = flatten(root, crate, name + ".rs", inputs)
        return f"{visibility or ''}mod {name} {{\n{body}\n}}"

    return re.sub(r"(?m)^(pub )?mod (\w+);[ \t]*$", child, text)


def bundle(root):
    inputs = {}
    sections = []
    for package, crate in [("engine", "crystaply_engine"), ("games/amazons", "crystaply_amazons")]:
        body = flatten(root, package, "lib.rs", inputs)
        sections.append(f"pub mod {crate} {{\n{body}\n}}")
    sections.append("use std::convert::TryFrom;")
    sections.append(flatten(root, "botzone", "main.rs", inputs))
    source = "\n".join(sections)
    if re.search(r"(?m)^\s*(?:pub\S*\s+)?mod\s+\w+\s*;|\b(?:include|include_str|include_bytes)!\s*\(", source):
        raise ValueError("项目存在未支持的外部模块或资源，停止生成")
    return source.encode("utf-8"), {path.relative_to(root).as_posix(): h for path, h in inputs.items()}


def git_info(root):
    def git(*args):
        return subprocess.run(["git", "--no-optional-locks", "-C", str(root), *args],
                              capture_output=True, check=True, timeout=10).stdout.strip()
    try:
        revision = git("rev-parse", "--verify", "HEAD").decode("ascii")
        return {"commit": revision, "dirty": bool(git("status", "--porcelain"))}
    except (OSError, subprocess.SubprocessError):
        return {"commit": None, "dirty": None}


def legal_opening(output):
    """Validate a full first turn, including arrows on the vacated square."""
    if not re.fullmatch(r"[0-7](?:[ \t]+[0-7]){5}", output.strip()):
        return False
    x, y, u, v, a, b = map(int, output.split())
    black = {(2, 0), (5, 0), (0, 2), (7, 2)}
    occupied = black | {(i, 7 - j) for i, j in black}

    def clear(start, end):
        dx, dy = end[0] - start[0], end[1] - start[1]
        length = max(abs(dx), abs(dy))
        if not length or (dx and dy and abs(dx) != abs(dy)):
            return False
        return all((start[0] + i * (dx // length), start[1] + i * (dy // length))
                   not in occupied for i in range(1, length + 1))

    if (x, y) not in black or not clear((x, y), (u, v)):
        return False
    occupied.remove((x, y))
    occupied.add((u, v))
    return clear((u, v), (a, b))


DATA_MARKER = b"const BOTZONE_DATA: Option<&str> = None;"
STORAGE_LIMIT = 256 * 1024 * 1024
PARAMS = ("CRYSTAPLY_PUCT_EXPLORATION", "CRYSTAPLY_PUCT_FPU", "CRYSTAPLY_TIME_MS")


def storage_path(version):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}", version) or re.fullmatch(
            r"(?i)con|prn|aux|nul|(?:com|lpt)[0-9]", version):
        raise ValueError("请指定安全的资源版本名（字母、数字、下划线和短横线）")
    return "data/amazons/" + version


def binding(version):
    return f'const BOTZONE_DATA: Option<&str> = Some("{storage_path(version)}");'.encode()


def unique_settings(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("运行配置包含重复字段")
    return result


def search_config(path, model):
    # Only the three inference settings cross the local configuration boundary.
    if path.stat().st_size > 16384:
        raise ValueError("运行配置过大")
    try:
        cfg = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_settings)
        if not isinstance(cfg, dict) or set(cfg) - set(PARAMS) - {"CRYSTAPLY_NN_MODEL"}:
            raise ValueError
        if any(type(cfg[key]) not in (str, int, float) for key in PARAMS):
            raise ValueError
        exploration, fpu = (float(cfg[key]) for key in PARAMS[:2])
        ms = str(cfg[PARAMS[2]])
        if not re.fullmatch("[1-9][0-9]{0,19}", ms):
            raise ValueError
        if not all(math.isfinite(v) and v >= 0 for v in (exploration, fpu)):
            raise ValueError
        body = struct.pack("<4sffQ", b"CPS1", exploration, fpu, int(ms))
    except (KeyError, ValueError, TypeError, OverflowError, struct.error):
        raise ValueError("运行配置无效，请核对时间和两项 PUCT 参数") from None
    return body + struct.pack("<I", zlib.crc32(body, zlib.crc32(model)))


def storage_assets(args, source):
    if not args.project or not args.runtime or args.data_version is None or len(args.model) != 1:
        raise ValueError("存储模式需要 --project、--data-version、--runtime 和一个 --model")
    folder = storage_path(args.data_version)
    if source.count(DATA_MARKER) != 1:
        raise ValueError("当前项目不支持存储模式，请检查 Botzone 入口")
    path = args.model[0]
    if not path.is_file() or not 16 <= path.stat().st_size <= STORAGE_LIMIT - 24:
        raise ValueError("模型文件大小无效或超出存储限额")
    model = path.read_bytes()
    magic, channels, blocks = struct.unpack_from("<8sII", model)
    planes = {b"CPAZNET1": 8, b"CPAZNET2": 16}.get(magic)
    if not planes or channels not in (16, 24, 32) or blocks > 64:
        raise ValueError("请使用支持的 CrystaPly 推理权重")
    stem = (9 * planes + 1) * channels
    residual = blocks * 2 * (9 * channels + 1) * channels
    head = (channels + 1) * 60
    if len(model) != 16 + 4 * (stem + residual + head):
        raise ValueError("模型长度与网络结构不匹配")
    cfg = search_config(args.runtime, model)
    assets = {folder + "/model.bin": model, folder + "/search.cfg": cfg}
    return source.replace(DATA_MARKER, binding(args.data_version)), assets


def write_assets(root, assets):
    for name, data in assets.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(data)


def describe_assets(assets):
    return [{"path": name, "bytes": len(data), "sha256": digest(data)}
            for name, data in assets.items()]


def verify_storage(folder, manifest, source):
    version = manifest.get("data_version")
    if version is None:
        if "storage" in manifest or b'const BOTZONE_DATA: Option<&str> = Some("' in source:
            raise ValueError("缺少存储文件清单")
        return
    directory = storage_path(version)
    if source.count(binding(version)) != 1:
        raise ValueError("源码和资源版本不匹配")
    assets = {}
    for filename in ("model.bin", "search.cfg"):
        name = directory + "/" + filename
        path = folder / name
        if (path.resolve() != folder.resolve() / name or path.is_symlink()
                or not path.is_file() or path.stat().st_size > STORAGE_LIMIT):
            raise ValueError("存储文件缺失或路径错误")
        assets[name] = path.read_bytes()
    if manifest.get("storage") != describe_assets(assets):
        raise ValueError("存储文件已变化，请重新打包并核对")


def compile_source(data, language, smoke, assets):
    if language == "py36":
        import ast
        ast.parse(data.decode("utf-8-sig"), feature_version=(3, 6))
        return "python3.6-syntax"
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / ("submission" + SUFFIX[language])
        binary = Path(tmp) / ("bot.exe" if sys.platform == "win32" else "bot")
        src.write_bytes(data)
        cmd = ["rustc", "-O"] if language == "rs" else ["g++", "-O2", "-std=c++17"]
        try:
            subprocess.run([*cmd, str(src), "-o", str(binary)], cwd=tmp, timeout=120, check=True)
            if smoke:
                # Only for the user's trusted local CrystaPly workspace.
                sample = "1\n-1 -1 -1 -1 -1 -1\n"
                if assets:
                    missing = subprocess.run([str(binary)], input=sample, text=True,
                                             capture_output=True, cwd=tmp, timeout=5)
                    if not missing.returncode or missing.stdout.strip():
                        raise ValueError("缺少存储文件时仍返回了走法")
                    write_assets(Path(tmp), assets)
                result = subprocess.run([str(binary)], input=sample, text=True,
                                        capture_output=True, cwd=tmp, timeout=5, check=True)
                if not legal_opening(result.stdout):
                    raise ValueError("打包版未通过当前 CrystaPly 开局样例")
        except subprocess.SubprocessError as exc:
            raise ValueError("本地编译或样例未通过") from exc
    return "compiled+opening" if smoke else "compiled"


def write_json(path, obj):
    with path.open("x", encoding="utf8") as stream:
        json.dump(obj, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def prepare(args):
    if not 3 <= len(args.name.strip()) <= 18 or len(args.description) > 100:
        raise ValueError("Bot 名需 3 至 18 个字符，描述最多 100 个字符")
    if not args.game.strip():
        raise ValueError("请指定游戏")
    if args.out.exists():
        raise ValueError("请指定尚不存在的发版目录")
    if args.project:
        if args.game.casefold() != "amazons" or args.language not in (None, "rs") or args.persistent:
            raise ValueError("当前 CrystaPly 使用 Amazons、Rust、简单交互和单次运行")
        lang = "rs"
        root = args.project.resolve()
        data, files = bundle(root)
    else:
        if args.smoke:
            raise ValueError("--smoke 仅用于自己的 CrystaPly 项目")
        root = args.source.resolve().parent
        lang = args.language or {".py": "py36", ".rs": "rs", ".cpp": "cpp17", ".cc": "cpp17"}.get(args.source.suffix.lower())
        if lang not in SUFFIX:
            raise ValueError("无法识别源码类型，请指定 --language")
        data = read_source(args.source)
        files = {args.source.name: digest(data)}
    assets = {}
    if args.data_version is not None or args.runtime is not None:
        data, assets = storage_assets(args, data)
    if len(data) > LIMIT:
        raise ValueError("打包结果超过 4 MiB")
    if args.skip_check and args.smoke:
        raise ValueError("--smoke 需要编译")
    validation = "skipped" if args.skip_check else compile_source(data, lang, args.smoke, assets)
    artifact = "submission" + SUFFIX[lang]
    manifest = {
        "status": "prepared", "created": timestamp(), "game": args.game, "name": args.name,
        "bot_id": args.bot_id, "operation": "update" if args.bot_id else "create",
        "description": args.description, "language": lang,
        "simple_io": bool(args.project or args.simple_io), "persistent": args.persistent,
        "visibility": args.visibility, "artifact": artifact, "sha256": digest(data),
        "bytes": len(data), "checks": validation, "files": files, "git": git_info(root),
        "models": [] if assets else [{"name": p.name, "sha256": digest(p.read_bytes())} for p in args.model],
    }
    args.out.mkdir(parents=True, exist_ok=False)
    if assets:
        (args.out / ".gitignore").write_text("*\n", encoding="ascii")
        manifest.update(data_version=args.data_version, storage=describe_assets(assets))
        write_assets(args.out, assets)
    (args.out / artifact).write_bytes(data)
    write_json(args.out / "manifest.json", manifest)
    return {**manifest, "path": str((args.out / artifact).resolve())}


def verify_downloads(download_dir, manifest):
    if not manifest.get("storage"):
        raise ValueError("此发版没有存储文件")
    for item in manifest["storage"]:
        path = download_dir / Path(item["path"]).name
        if (path.is_symlink() or not path.is_file() or path.stat().st_size != item["bytes"]
                or digest(path.read_bytes()) != item["sha256"]):
            raise ValueError("回读的存储文件与清单不匹配")


def verify(folder):
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf8"))
    filename = "submission" + SUFFIX[manifest["language"]]
    artifact = folder / filename
    if manifest["artifact"] != filename or artifact.is_symlink():
        raise ValueError("提交文件路径不匹配")
    data = read_source(artifact)
    if digest(data) != manifest["sha256"] or len(data) != manifest["bytes"]:
        raise ValueError("提交文件已变化，请重新打包并核对")
    verify_storage(folder, manifest, data)
    return {**manifest, "path": str(artifact.resolve())}


def main():
    os.environ.pop("BOTZONE_COOKIE", None)
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    pack = sub.add_parser("prepare")
    source = pack.add_mutually_exclusive_group(required=True)
    source.add_argument("--project", type=Path, help="CrystaPly 仓库根目录")
    source.add_argument("--source", type=Path, help="单文件源码")
    pack.add_argument("--game", required=True)
    pack.add_argument("--name", required=True)
    pack.add_argument("--bot-id", type=object_id, help="更新已有 Bot 时必填")
    pack.add_argument("--description", default="")
    pack.add_argument("--language", choices=SUFFIX)
    pack.add_argument("--model", type=Path, action="append", default=[])
    pack.add_argument("--data-version", help="CrystaPly 存储模式的独立版本目录名")
    pack.add_argument("--runtime", type=Path, help="本地推理配置 JSON，仅用于存储模式")
    pack.add_argument("--visibility", choices=["private", "public", "unchanged"])
    pack.add_argument("--simple-io", action="store_true")
    pack.add_argument("--persistent", action="store_true")
    pack.add_argument("--skip-check", action="store_true")
    pack.add_argument("--smoke", action="store_true", help="运行自己受信任项目的开局样例")
    pack.add_argument("--out", required=True, type=Path)
    check = sub.add_parser("verify")
    check.add_argument("folder", type=Path)
    check.add_argument("--download-dir", type=Path, help="复核网页回读的 model.bin 和 search.cfg")
    record = sub.add_parser("record", help="本地记录已经在网页确认的发版结果")
    record.add_argument("folder", type=Path)
    record.add_argument("--bot-id", type=object_id, required=True)
    record.add_argument("--version", type=int, required=True)
    record.add_argument("--version-id", type=object_id, required=True)
    args = cli.parse_args()
    if args.action == "prepare":
        if not args.visibility:
            args.visibility = "unchanged" if args.bot_id else "private"
        if not args.bot_id and args.visibility == "unchanged":
            cli.error("新 Bot 请指定 private 或 public")
        return prepare(args)
    verified = verify(args.folder)
    if args.action == "verify":
        if args.download_dir is not None:
            if "storage" in verified and args.download_dir.resolve() == (
                    args.folder / storage_path(verified["data_version"])).resolve():
                raise ValueError("请另存回读文件，不能用原始目录代替")
            verify_downloads(args.download_dir, verified)
            verified["downloads_match"] = True
        return verified
    if args.version < 0 or verified["bot_id"] not in (None, args.bot_id):
        raise ValueError("版本号或 Bot ID 不正确")
    receipt = {"bot_id": args.bot_id, "version": args.version, "version_id": args.version_id,
               "sha256": verified["sha256"], "recorded_at": timestamp(), "origin": "manual"}
    if "storage" in verified:
        receipt.update(data_version=verified["data_version"], storage=verified["storage"])
    write_json(args.folder / "receipt.json", receipt)
    return receipt


if __name__ == "__main__":
    sys.exit(run(main))
