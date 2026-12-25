"""Prepare, verify, publish and record Botzone artifacts."""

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

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _botzone import ID, object_id, positive, publish, run, storage, timestamp
from _botzone.session import Session
from _botzone.matchlist import for_version, verify_replay
from _botzone.versions import public_bot
from _botzone.persistent import MARKER, initial_board, play_move, smoke_session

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
    return play_move(initial_board(), 0, output)


KEEP_OFF = b"const BOTZONE_KEEP_RUNNING: bool = false;"
KEEP_ON = b"const BOTZONE_KEEP_RUNNING: bool = true;"
ENV_MODE = b'std::env::var("CRYSTAPLY_KEEP_RUNNING").as_deref() == Ok("1")'


def configure_protocol(source, persistent, stored):
    if not persistent:
        if KEEP_ON in source:
            raise ValueError("入口已开启长时运行，请检查打包设置")
        return source
    if source.count(KEEP_OFF) != 1 or KEEP_ON in source or MARKER.encode() not in source:
        raise ValueError("入口不支持长时运行，请选择包含逐手读取和重启恢复的项目工作树")
    if not stored:
        if source.count(ENV_MODE) != 1:
            raise ValueError("无法绑定无存储模式的长时运行开关")
        source = source.replace(ENV_MODE, b"BOTZONE_KEEP_RUNNING")
    return source.replace(KEEP_OFF, KEEP_ON)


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


def validate_model(model):
    """Check serialized float counts before preparing any storage resources."""
    if len(model) < 16:
        raise ValueError("模型文件过短")
    magic, channels, blocks = struct.unpack_from("<8sII", model)
    formats = {
        b"CPAZNET1": (8, False), b"CPAZNET2": (16, False),
        b"CPAZNET3": (8, True), b"CPAZNET4": (16, True),
    }
    if magic not in formats or channels not in (16, 24, 32, 48) or blocks > 64:
        raise ValueError("请使用支持的 CrystaPly 推理权重")
    planes, context = formats[magic]
    if context and not blocks:
        raise ValueError("全局特征模型至少需要一个残差块")
    stem = (9 * planes + 1) * channels
    residual = blocks * 2 * (9 * channels + 1) * channels
    head = (channels + 1) * 60
    gates = blocks * (2 * channels + 1) * 2 * channels if context else 0
    if len(model) != 16 + 4 * (stem + residual + head + gates):
        raise ValueError("模型长度与网络结构不匹配")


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
    validate_model(model)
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


def check_dependencies(command, folder, sample, assets):
    """Test missing files independently before restoring both temporary resources."""
    def expect_failure():
        missing = subprocess.run(command, input=sample, text=True, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, cwd=folder, timeout=5)
        if not missing.returncode or missing.stdout.strip():
            raise ValueError("缺少模型或配置时仍成功运行或输出了走法")

    expect_failure()
    write_assets(folder, assets)
    for name, data in assets.items():
        path = folder / name
        path.unlink()
        try:
            expect_failure()
        finally:
            with path.open("xb") as stream:
                stream.write(data)


def compile_source(data, language, smoke, assets, persistent=False):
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
                    check_dependencies([str(binary)], Path(tmp), sample, assets)
                if persistent:
                    smoke_session([str(binary)], Path(tmp), assets=assets)
                    return "compiled+persistent"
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


def inherit_target(args):
    """Keep the most recent verified receipt as a local profile, without copying any assets."""
    old = verify(args.from_release)
    receipt = release_status(args.from_release, old)
    if (not receipt["created"] or not old["description_valid"] or old["visibility"] not in
            ("private", "public", "unchanged") or type(old["persistent"]) is not bool
            or type(old["simple_io"]) is not bool):
        raise ValueError("原发版缺少可核验的目标或回执")
    if old.get("storage") and (not args.data_version or old["data_version"] == args.data_version):
        raise ValueError("请为新模型指定独立的资源目录")
    for key in ("game", "name", "language", "description", "visibility", "persistent", "simple_io"):
        if getattr(args, key) not in (None, old[key]):
            raise ValueError("参数与要沿用的目标设置冲突，请核对当前发版目标")
        setattr(args, key, old[key])
    if args.project and (not args.simple_io or args.language != "rs"):
        raise ValueError("原发版交互方式或语言与项目不匹配")
    if args.bot_id and args.bot_id != receipt["bot_id"]:
        raise ValueError("指定 Bot ID 与原回执不符")
    args.bot_id = receipt["bot_id"]
    if args.base_version_id and args.base_version_id != receipt["version_id"]:
        raise ValueError("指定的基线版本与原回执不符")
    args.base_version_id = receipt["version_id"]


def prepare(args):
    args.description = (args.game if args.description is None else args.description).strip()
    if not 3 <= len(args.name.strip()) <= 18 or not 1 <= len(args.description) <= 100:
        raise ValueError("Bot 名需 3 至 18 个字符，描述不能为空且最多 100 个字符")
    if not args.game.strip():
        raise ValueError("请指定游戏")
    if args.out.exists():
        raise ValueError("请指定尚不存在的发版目录")
    if args.project:
        if args.game.casefold() != "amazons" or args.language not in (None, "rs"):
            raise ValueError("当前 CrystaPly 使用 Amazons、Rust 和简单交互")
        lang = "rs"
        root = args.project.resolve()
        data, files = bundle(root)
    else:
        root = args.source.resolve().parent
        lang = args.language or {".py": "py36", ".rs": "rs", ".cpp": "cpp17", ".cc": "cpp17"}.get(args.source.suffix.lower())
        if lang not in SUFFIX:
            raise ValueError("无法识别源码类型，请指定 --language")
        if args.smoke and not (args.simple_io and args.game.casefold() == "amazons" and lang != "py36"):
            raise ValueError("--smoke 需要可信的 Amazons 简单交互 Rust 或 C++ 程序")
        data = read_source(args.source)
        files = {args.source.name: digest(data)}
    assets = {}
    if args.data_version is not None or args.runtime is not None:
        data, assets = storage_assets(args, data)
    if args.project:
        if args.persistent is None:
            if assets and not args.skip_check:
                raise ValueError("神经网络发版请明确使用 --persistent 或 --single-run")
            args.persistent = False
        data = configure_protocol(data, args.persistent, bool(assets))
    if len(data) > LIMIT:
        raise ValueError("打包结果超过 4 MiB")
    if args.skip_check and args.smoke:
        raise ValueError("--smoke 需要编译")
    validation = "skipped" if args.skip_check else compile_source(data, lang, args.smoke, assets, bool(args.persistent))
    artifact = "submission" + SUFFIX[lang]
    manifest = {
        "status": "prepared", "created": timestamp(), "game": args.game, "name": args.name,
        "bot_id": args.bot_id, "operation": "update" if args.bot_id else "create",
        "description": args.description, "language": lang,
        "simple_io": bool(args.project or args.simple_io), "persistent": bool(args.persistent),
        "project": bool(args.project),
        "visibility": args.visibility, "artifact": artifact, "sha256": digest(data),
        "bytes": len(data), "checks": validation, "files": files, "git": git_info(root),
        "models": [] if assets else [{"name": p.name, "sha256": digest(p.read_bytes())} for p in args.model],
    }
    if args.base_version_id:
        manifest["base_version_id"] = args.base_version_id
    args.out.mkdir(parents=True, exist_ok=False)
    (args.out / ".gitignore").write_text("*\n", encoding="ascii")
    if assets:
        manifest.update(data_version=args.data_version, storage=describe_assets(assets))
        write_assets(args.out, assets)
    (args.out / artifact).write_bytes(data)
    write_json(args.out / "manifest.json", manifest)
    return preflight({**manifest, "path": str((args.out / artifact).resolve())})


PENDING_SUFFIXES = (".crdownload", ".part", ".tmp")


def verify_downloads(folder, download_dir, manifest, names):
    if not manifest.get("storage"):
        raise ValueError("此发版没有存储文件")
    if not download_dir.is_dir():
        raise ValueError("请指定独立的回读目录")
    files = {}
    for item in manifest["storage"]:
        name = Path(item["path"]).name
        supplied = names.get(name)
        pattern = re.escape(Path(name).stem) + r"(?: \([0-9]+\))?" + re.escape(Path(name).suffix)
        if supplied:
            if (Path(supplied).name != supplied or "/" in supplied or "\\" in supplied or ":" in supplied
                    or (not re.fullmatch(pattern, supplied, re.I)
                        and not supplied.lower().endswith(PENDING_SUFFIXES))):
                raise ValueError("请指定回读目录内的原文件名、浏览器编号副本或临时文件名")
            path = download_dir / supplied
        else:
            pattern += r"(?:\.(?:crdownload|part|tmp))?"
            found = [p for p in download_dir.iterdir() if re.fullmatch(pattern, p.name, re.I)]
            if len(found) != 1:
                raise ValueError("回读目录缺少文件或存在多个候选，请核实本次下载")
            path = found[0]
        if path.is_symlink() or not path.is_file() or path.samefile(folder / item["path"]):
            raise ValueError("请使用单独下载的文件，不能用原始文件或链接代替")
        pending = path.suffix.lower() in PENDING_SUFFIXES
        match = path.stat().st_size == item["bytes"] and digest(path.read_bytes()) == item["sha256"]
        if not match and not pending:
            raise ValueError("回读的存储文件与清单不匹配")
        files[name] = {"pending": pending, "content_matches": match}
    complete = not any(f["pending"] for f in files.values())
    return {"download_status": "complete" if complete else "pending", "downloads_match": complete,
            "content_matches": all(f["content_matches"] for f in files.values()), "download_checks": files}


def preflight(manifest, downloads=None):
    result = dict(manifest)
    description = result.get("description")
    ok = isinstance(description, str) and bool(description.strip()) and len(description) <= 100
    result["description_valid"] = ok
    storage = bool(result.get("storage"))
    result.update(downloads or {"download_status": "unchecked" if storage else "not_required",
                                "content_matches": None, "downloads_match": None})
    if result.get("persistent"):
        ok = ok and result["checks"] == "compiled+persistent" and result["simple_io"] is True
        if storage:
            ok = ok and result["downloads_match"] is True
    elif storage:
        ok = ok and result["checks"] == "compiled+opening" and result["downloads_match"] is True
    else:
        ok = ok and result["checks"] in ("compiled", "compiled+opening", "python3.6-syntax")
    result["ready_to_submit"] = ok
    return result


def verify(folder):
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf8"))
    filename = "submission" + SUFFIX[manifest["language"]]
    artifact = folder / filename
    if manifest["artifact"] != filename or artifact.is_symlink():
        raise ValueError("提交文件路径不匹配")
    data = read_source(artifact)
    if digest(data) != manifest["sha256"] or len(data) != manifest["bytes"]:
        raise ValueError("提交文件已变化，请重新打包并核对")
    if manifest.get("project") or "storage" in manifest:
        if (manifest.get("persistent") is not (data.count(KEEP_ON) == 1)
                or manifest.get("simple_io") is not True or manifest["language"] != "rs"):
            raise ValueError("打包源码与清单中的交互模式不符")
    verify_storage(folder, manifest, data)
    return preflight({**manifest, "path": str(artifact.resolve())})


def release_status(folder, verified):
    """Read only local evidence. Never infer platform results from local builds."""
    result = {"created": False, "compilation": "unknown", "runtime": "unknown",
              "match_id": None, "local_check": verified["checks"], "observations": 0}
    result["submission_pending"] = (folder / "submission.pending.json").is_file()
    receipt_path = folder / "receipt.json"
    if not receipt_path.exists():
        return result
    receipt = json.loads(receipt_path.read_text(encoding="utf8"))
    if (receipt["sha256"] != verified["sha256"] or receipt.get("storage") != verified.get("storage")
            or receipt.get("data_version") != verified.get("data_version")
            or verified["bot_id"] not in (None, receipt["bot_id"])
            or not re.fullmatch(ID, receipt["version_id"]) or not re.fullmatch(ID, receipt["bot_id"])
            or type(receipt["version"]) is not int or receipt["version"] < 0):
        raise ValueError("发版回执与当前清单不符")
    result.update(created=True, submission_pending=False, origin=receipt.get("origin", "manual"), bot_id=receipt["bot_id"],
                  version=receipt["version"], version_id=receipt["version_id"])
    log = folder / "observations.jsonl"
    if log.is_file():
        with log.open(encoding="utf8") as stream:
            for line in stream:
                row = json.loads(line)
                stage, state = row["stage"], row["state"]
                if (not line.endswith("\n") or row["version_id"] != receipt["version_id"]
                        or stage not in ("compilation", "runtime") or state not in ("passed", "failed", "pending")):
                    raise ValueError("后续核验记录无效")
                if stage == "runtime":
                    if state == "pending" or not re.fullmatch(ID, row["match_id"]):
                        raise ValueError("线上运行记录缺少对局 ID")
                    result["match_id"] = row["match_id"]
                result[stage] = state
                result["observations"] += 1
    return result


def observe(args, verified):
    previous = release_status(args.folder, verified)
    if not previous["created"] or previous["version_id"] != args.version_id:
        raise ValueError("请先确认发版回执和复制 ID")
    if bool(args.runtime) != bool(args.match_id):
        raise ValueError("--runtime 与真实线上对局的 --match-id 必须同时提供")
    row = {"version_id": args.version_id, "recorded_at": timestamp(), "origin": "manual",
           "stage": "runtime" if args.runtime else "compilation", "state": args.runtime or args.compilation,
           "match_id": args.match_id}
    log = args.folder / "observations.jsonl"
    if log.is_symlink():
        raise ValueError("禁止写入链接")
    with log.open("a", encoding="utf8") as stream:
        stream.write(json.dumps(row, ensure_ascii=True) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    return release_status(args.folder, verified)


def audit(args, verified):
    """Compare target metadata before an update or after recording a release."""
    saved = release_status(args.folder, verified)
    bot_id = saved.get("bot_id") or verified["bot_id"]
    if not bot_id:
        raise ValueError("新建前没有绑定 Bot ID，请先核实创建结果并记录回执")
    if args.selftest and not saved["created"]:
        raise ValueError("请先记录已创建的版本，再核验自测")
    live = public_bot(bot_id)
    expected = {key: verified[key] for key in ("name", "persistent", "simple_io")}
    if saved["created"]:
        expected["description"] = verified["description"]
    expected.update(author_id=args.author_id, latest_extension=verified["language"])
    if verified["visibility"] != "unchanged":
        expected["open_source"] = verified["visibility"] == "public"
    if saved["created"]:
        expected.update(version=saved["version"], version_id=saved["version_id"], disabled=False)
    elif "base_version_id" in verified:
        expected.update(version_id=verified["base_version_id"], disabled=False)
    conflicts = [key for key, value in expected.items() if live[key] != value]
    if verified["game"].casefold() != live["game"].casefold():
        conflicts.append("game")
    if verified["visibility"] not in ("public", "private"):
        conflicts.append("visibility_unpinned")
    if not saved["created"] and not verified.get("base_version_id"):
        conflicts.append("base_version_missing")
    out = dict(remote=live, local=saved, conflicts=conflicts, metadata_match=not conflicts,
               description_change=verified["description"] != live["description"],
               phase="published" if saved["created"] else "before_update",
               ready_for_update=not saved["created"] and not conflicts and verified["ready_to_submit"],
               downloads=verified["download_status"])
    if args.selftest:
        if conflicts:
            raise ValueError("公开元数据与指定发版不符，不能核实对局")
        matches = for_version(live, args.pages, args.before)
        rows = [r for r in matches["matches"] if r["match_id"] == args.selftest and r["selfplay"]]
        if len(rows) != 1:
            raise ValueError("公开列表没有该版本的指定自测，请核对 ID 和扫描范围")
        proof = verify_replay(rows[0], live)
        ok = (proof["seats"] == [0, 1] and not proof.get("judge_error") and proof.get("legal_finish", True)
              and all(p["actions"] > 0 and p["verdicts"] == {"OK": p["actions"]} for p in proof["players"]))
        out.update(selftest=proof, runtime="passed" if ok else "failed",
                   compilation_evidence="inferred_from_play" if ok else "unknown")
    return out


def online(args):
    if args.action == "storage" and args.operation in ("list", "usage"):
        client = Session()
        client.require(args.author_id)
        result = storage.listing(client, getattr(args, "path", ""))
        if args.operation == "usage":
            result.pop("entries")
        return result
    manifest = verify(args.folder)
    if args.action == "storage" and args.operation in ("verify", "download"):
        client = Session()
        client.require(args.author_id)
        return storage.readback(client, manifest, getattr(args, "out", None))
    if (manifest["visibility"] not in ("private", "public") or manifest.get("models")
            or any(type(manifest[key]) is not bool for key in ("simple_io", "persistent"))
            or not 3 <= len(manifest["name"].strip()) <= 18
            or manifest["operation"] != ("update" if manifest["bot_id"] else "create")
            or not manifest["description_valid"] or manifest["checks"] == "skipped"):
        raise ValueError("请核对名称、描述、可见性、资源打包和编译检查")
    if release_status(args.folder, manifest)["created"]:
        raise ValueError("此提交包已有回执，请核对 status 或 audit")
    client = Session()
    if args.action == "storage":
        required = "compiled+persistent" if manifest["persistent"] else "compiled+opening"
        if not manifest.get("storage") or manifest["checks"] != required:
            raise ValueError("上传需要通过对应运行检查的存储版提交包")
        publish.target(client.require(args.author_id), manifest, args.author_id)
        return storage.upload(client, args.folder, manifest, args.apply)
    if manifest.get("storage"):
        client.require(args.author_id)
        manifest = preflight(manifest, storage.readback(client, manifest))
    if not manifest["ready_to_submit"]:
        raise ValueError("提交包未通过本地验证或远端回读")
    return publish.publish(client, args, manifest, write_json)


def main():
    os.environ.pop("BOTZONE_LOCALAI_KEY", None)
    cli = argparse.ArgumentParser(description="打包、核验、管理存储和发布 Bot。线上变更默认只预览。")
    sub = cli.add_subparsers(dest="action", required=True)
    pack = sub.add_parser("prepare", help="本地生成新提交包和清单")
    source = pack.add_mutually_exclusive_group(required=True)
    source.add_argument("--project", type=Path, help="CrystaPly 仓库根目录")
    source.add_argument("--source", type=Path, help="单文件源码")
    pack.add_argument("--game")
    pack.add_argument("--name")
    pack.add_argument("--from-release", type=Path, help="沿用旧发版目标、协议与可见性，锁定其复制 ID")
    pack.add_argument("--bot-id", type=object_id, help="手工指定更新目标时使用，与 --base-version-id 配套")
    pack.add_argument("--base-version-id", type=object_id, help="更新前已核实的复制 ID")
    pack.add_argument("--description", help="非空的公开描述，省略时用游戏名")
    pack.add_argument("--language", choices=SUFFIX)
    pack.add_argument("--model", type=Path, action="append", default=[])
    pack.add_argument("--data-version", help="CrystaPly 存储模式的独立版本目录名")
    pack.add_argument("--runtime", type=Path, help="本地推理配置 JSON，仅用于存储模式")
    pack.add_argument("--visibility", choices=["private", "public", "unchanged"])
    pack.add_argument("--simple-io", action="store_true", default=None)
    mode = pack.add_mutually_exclusive_group()
    mode.add_argument("--persistent", action="store_true", default=None, help="启用常驻入口，配合 --smoke 验证续弈和重启")
    mode.add_argument("--single-run", dest="persistent", action="store_false", default=None)
    pack.add_argument("--skip-check", action="store_true")
    pack.add_argument("--smoke", action="store_true", help="运行自己受信任项目的开局样例")
    pack.add_argument("--out", required=True, type=Path)
    audit_cli = sub.add_parser("audit", help="匿名核对线上目标、回执和已有自测",
                               description="更新前需 phase=before_update 且 ready_for_update=true。存储版须另带 --download-dir 并核对 downloads=complete。")
    audit_cli.add_argument("folder", type=Path)
    audit_cli.add_argument("--author-id", required=True, type=object_id, help="预期作者的账号 ID")
    audit_cli.add_argument("--selftest", type=object_id, help="已完成的同版本自测 ID")
    audit_cli.add_argument("--pages", type=positive, default=1)
    audit_cli.add_argument("--before", type=object_id)
    audit_cli.add_argument("--download-dir", type=Path)
    audit_cli.add_argument("--model-download")
    audit_cli.add_argument("--config-download")
    check = sub.add_parser("verify", help="只核对本地文件和回读内容",
                           description="ready_to_submit 仅表示本地核验通过。更新已有 Bot 请再运行 audit。")
    check.add_argument("folder", type=Path)
    check.add_argument("--download-dir", type=Path, help="复核网页回读的 model.bin 和 search.cfg")
    check.add_argument("--model-download", help="回读目录中的模型文件名，可供核对浏览器临时文件")
    check.add_argument("--config-download", help="回读目录中的配置文件名，可供核对浏览器临时文件")
    status = sub.add_parser("status", help="查看本地保存的发版、编译和运行证据")
    status.add_argument("folder", type=Path)
    evidence = sub.add_parser("observe", help="在本地追加人工核实的线上状态")
    evidence.add_argument("folder", type=Path)
    evidence.add_argument("--version-id", type=object_id, required=True)
    event = evidence.add_mutually_exclusive_group(required=True)
    event.add_argument("--compilation", choices=["pending", "passed", "failed"])
    event.add_argument("--runtime", choices=["passed", "failed"])
    evidence.add_argument("--match-id", type=object_id)
    record = sub.add_parser("record", help="本地记录已经在网页确认的发版结果")
    record.add_argument("folder", type=Path)
    record.add_argument("--bot-id", type=object_id, required=True)
    record.add_argument("--version", type=int, required=True)
    record.add_argument("--version-id", type=object_id, required=True)
    storage.arguments(sub)
    publish.arguments(sub)
    args = cli.parse_args()
    if args.action in ("storage", "publish"):
        return online(args)
    os.environ.pop("BOTZONE_COOKIE", None)
    if args.action == "prepare":
        if args.from_release:
            inherit_target(args)
        if args.base_version_id and (not args.bot_id or args.base_version_id == args.bot_id):
            cli.error("基线复制 ID 须与 Bot ID 一起提供且两者不同")
        if not args.game or not args.name:
            cli.error("请指定 --game 和 --name 或 --from-release")
        if args.smoke:
            for key in ("CRYSTAPLY_KEEP_RUNNING", "CRYSTAPLY_NN_MODEL"):
                os.environ.pop(key, None)
        if not args.visibility:
            args.visibility = "unchanged" if args.bot_id else "private"
        if not args.bot_id and args.visibility == "unchanged":
            cli.error("新 Bot 请指定 private 或 public")
        return prepare(args)
    verified = verify(args.folder)
    if args.action == "status":
        return release_status(args.folder, verified)
    if args.action == "observe":
        return observe(args, verified)
    if args.action in ("verify", "audit"):
        if args.download_dir is not None:
            names = {"model.bin": args.model_download, "search.cfg": args.config_download}
            verified = preflight(verified, verify_downloads(args.folder, args.download_dir, verified, names))
        elif args.model_download or args.config_download:
            raise ValueError("指定回读文件名时需要 --download-dir")
        return audit(args, verified) if args.action == "audit" else verified
    if args.version_id == args.bot_id:
        raise ValueError("Bot ID 和版本复制 ID 必须不同")
    if args.version_id == verified.get("base_version_id"):
        raise ValueError("不能将原版本登记为新的发版")
    if args.version < 0 or verified["bot_id"] not in (None, args.bot_id):
        raise ValueError("版本号或 Bot ID 不正确")
    receipt = {"created": True, "compilation": "unknown", "runtime": "unknown",
               "bot_id": args.bot_id, "version": args.version, "version_id": args.version_id,
               "sha256": verified["sha256"], "recorded_at": timestamp(), "origin": "manual"}
    if "storage" in verified:
        receipt.update(data_version=verified["data_version"], storage=verified["storage"])
    write_json(args.folder / "receipt.json", receipt)
    return receipt


if __name__ == "__main__":
    sys.exit(run(main))
