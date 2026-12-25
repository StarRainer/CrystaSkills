"""Register ready-to-submit source and verify Botzone release evidence."""

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _botzone import ID, object_id, positive, publish, run, storage, timestamp
from _botzone.session import Session
from _botzone.matchlist import for_version, verify_replay
from _botzone.versions import public_bot

LIMIT = 4 * 1024 * 1024
STORAGE_LIMIT = 256 * 1024 * 1024
PENDING_SUFFIXES = (".crdownload", ".part", ".tmp")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_source(path):
    with path.open("rb") as stream:
        data = stream.read(LIMIT + 1)
    if not data.strip() or len(data) > LIMIT or b"\0" in data:
        raise ValueError("源码为空、包含二进制数据或超过 4 MiB")
    data.decode("utf-8-sig")
    return data


def write_assets(root, assets):
    for name, data in assets.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(data)


def describe_assets(assets):
    return [{"path": name, "bytes": len(data), "sha256": digest(data)}
            for name, data in assets.items()]


def unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("项目清单含重复字段")
    return result


def safe_name(name):
    if (not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]*", name)
            or name.endswith(".") or re.fullmatch(r"(?i)con|prn|aux|nul|(?:com|lpt)[0-9]", name.split(".")[0])):
        raise ValueError("请使用安全的文件或目录名")
    return name


def local_file(folder, name):
    path = folder / name
    if path.is_symlink() or path.resolve() != folder.resolve() / name or not path.is_file():
        raise ValueError("提交件缺失或路径不安全")
    return path


def file_identity(path):
    # Detect the original input even through a hard link, without recording its local path.
    info = path.stat()
    key = f"{info.st_dev}:{info.st_ino}" if info.st_ino else os.path.normcase(str(path.resolve()))
    return digest(os.fsencode(key))


def read_files(folder, manifest):
    name = safe_name(manifest["artifact"])
    if name.lower() in ("build.json", "manifest.json", "receipt.json", "submission.pending.json", "observations.jsonl"):
        raise ValueError("源码文件名与清单或回执冲突")
    data = read_source(local_file(folder, name))
    if type(manifest["bytes"]) is not int or len(data) != manifest["bytes"] or digest(data) != manifest["sha256"]:
        raise ValueError("提交文件已变化，请重新核对项目产物")
    items = manifest.get("storage", [])
    if not isinstance(items, list) or (not items and manifest.get("data_version") is not None):
        raise ValueError("存储清单无效")
    assets, names = {}, set()
    directory = None
    total = 0
    for item in items:
        path = item["path"]
        parts = path.split("/")
        if len(parts) < 3 or parts[0] != "data":
            raise ValueError("存储文件须位于 data/ 下的独立目录")
        if parts[-1].lower().endswith(PENDING_SUFFIXES):
            raise ValueError("资源不能使用未完成下载的临时扩展名")
        for value in parts[1:]:
            safe_name(value)
        if directory is None:
            directory = parts[:-1]
        if parts[:-1] != directory or parts[-1].casefold() in names:
            raise ValueError("资源必须在同一目录且不能重名")
        names.add(parts[-1].casefold())
        asset = local_file(folder, path)
        size = asset.stat().st_size
        total += size
        if not size or total > STORAGE_LIMIT or type(item["bytes"]) is not int or size != item["bytes"]:
            raise ValueError("存储文件大小错误或超出限额")
        assets[path] = storage.checked(asset.read_bytes(), item)
    if directory and manifest.get("data_version", directory[-1]) != directory[-1]:
        raise ValueError("资源目录与版本不匹配")
    return data, assets


def bind(args, values, fields):
    for key in fields:
        if getattr(args, key) not in (None, values[key]):
            raise ValueError("指定设置与项目产物或旧版回执冲突：" + key)
        setattr(args, key, values[key])


def write_json(path, obj):
    with path.open("x", encoding="utf8") as stream:
        json.dump(obj, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def inherit_target(args):
    """Keep the most recent verified receipt as a local profile, without copying any assets."""
    old = verify(args.from_release)
    receipt = release_status(args.from_release, old)
    if (not receipt["created"] or not old["description_valid"] or old["visibility"] not in
            ("private", "public") or type(old["persistent"]) is not bool
            or type(old["simple_io"]) is not bool):
        raise ValueError("原发版缺少可核验的目标或回执")
    bind(args, old, ("game", "name", "language", "description", "visibility", "persistent", "simple_io"))
    if args.bot_id and args.bot_id != receipt["bot_id"]:
        raise ValueError("指定 Bot ID 与原回执不符")
    args.bot_id = receipt["bot_id"]
    if args.base_version_id and args.base_version_id != receipt["version_id"]:
        raise ValueError("指定的基线版本与原回执不符")
    args.base_version_id = receipt["version_id"]
    return {item["path"].rpartition("/")[0] for item in old.get("storage", [])}


def prepare(args):
    previous = inherit_target(args) if args.from_release else set()
    if bool(args.bot_id) != bool(args.base_version_id) or (args.bot_id and args.base_version_id == args.bot_id):
        raise ValueError("更新须配对提供不同的 --bot-id 和 --base-version-id")
    if args.bot_id and not args.visibility:
        raise ValueError("更新须用 --visibility 指定已核实的可见性")
    if args.bundle:
        if args.checked:
            raise ValueError("项目产物的测试结果须来自 build.json")
        if not (args.bundle / "build.json").is_file():
            raise ValueError("成品目录需要项目生成的 build.json，独立源码可用 --source")
        build = json.loads(local_file(args.bundle, "build.json").read_text(encoding="utf-8-sig"),
                           object_pairs_hook=unique_fields)
        if (build.get("checked") is not True or type(build["simple_io"]) is not bool
                or type(build["persistent"]) is not bool):
            raise ValueError("缺少已通过的项目检查或交互设置")
        bind(args, build, ("game", "language", "simple_io", "persistent"))
        artifact = build["artifact"]
        data, assets = read_files(args.bundle, build)
        checks = "project"
    else:
        if args.source.is_symlink() or not args.source.is_file():
            raise ValueError("请提供独立源码文件")
        data, assets = read_source(args.source), {}
        artifact = safe_name("submission" + args.source.suffix)
        checks = "manual" if args.checked else "unchecked"
    if previous and (not assets or any(path.rpartition("/")[0] in previous for path in assets)):
        raise ValueError("更新存储版时请使用独立的新资源目录")
    if (not isinstance(args.game, str) or not args.name
            or not re.fullmatch(r"[a-zA-Z0-9_+-]{1,16}", args.language or "")):
        raise ValueError("请指定游戏、Bot 名称和平台语言编号")
    args.visibility = args.visibility or "private"
    args.description = (args.game if args.description is None else args.description).strip()
    if not 3 <= len(args.name.strip()) <= 18 or not 1 <= len(args.description) <= 100:
        raise ValueError("Bot 名需 3 至 18 个字符，描述不能为空且最多 100 个字符")
    if not args.game.strip():
        raise ValueError("请指定游戏")
    if args.out.exists():
        raise ValueError("请指定尚不存在的发版目录")
    manifest = {
        "status": "prepared", "created": timestamp(), "game": args.game, "name": args.name,
        "bot_id": args.bot_id, "operation": "update" if args.bot_id else "create",
        "description": args.description, "language": args.language,
        "simple_io": bool(args.simple_io), "persistent": bool(args.persistent),
        "visibility": args.visibility, "artifact": artifact, "sha256": digest(data),
        "bytes": len(data), "checks": checks,
    }
    if args.base_version_id:
        manifest["base_version_id"] = args.base_version_id
    args.out.mkdir(parents=True, exist_ok=False)
    (args.out / ".gitignore").write_text("*\n", encoding="ascii")
    if assets:
        manifest.update(data_version=Path(next(iter(assets))).parent.name, storage=describe_assets(assets))
        manifest["input_files"] = [file_identity(args.bundle / path) for path in assets]
        write_assets(args.out, assets)
    (args.out / artifact).write_bytes(data)
    manifest["input_sha256"] = input_digest(manifest)
    write_json(args.out / "manifest.json", manifest)
    return preflight({**manifest, "path": str((args.out / artifact).resolve())})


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
        if (path.is_symlink() or not path.is_file() or path.samefile(folder / item["path"])
                or file_identity(path) in manifest.get("input_files", [])):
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
    ok = ok and checked_release(result) and (not storage or result["downloads_match"] is True)
    result["ready_to_submit"] = ok and not result.get("models")
    return result


def checked_release(manifest):
    checks = manifest["checks"]
    if checks in ("project", "manual"):
        return True
    # Existing releases store the original build verdict instead of its origin.
    if manifest.get("persistent"):
        return checks == "compiled+persistent" and manifest["simple_io"] is True
    if manifest.get("storage"):
        return checks == "compiled+opening"
    return checks in ("compiled", "compiled+opening", "python3.6-syntax")


def input_digest(manifest):
    # Detect accidental edits to the registered target, protocol or file list.
    fields = ("game", "language", "simple_io", "persistent", "checks", "artifact", "sha256", "storage",
              "input_files", "data_version", "bot_id", "base_version_id", "visibility", "name", "description")
    values = {key: manifest.get(key) for key in fields}
    return digest(json.dumps(values, sort_keys=True, separators=(",", ":")).encode())


def verify(folder):
    manifest = json.loads(local_file(folder, "manifest.json").read_text(encoding="utf8"),
                          object_pairs_hook=unique_fields)
    if "input_sha256" in manifest or manifest["checks"] in ("project", "manual", "unchecked"):
        if manifest.get("input_sha256") != input_digest(manifest):
            raise ValueError("已登记的目标、文件或交互设置发生变化，请重新登记")
    read_files(folder, manifest)
    return preflight({**manifest, "path": str((folder / manifest["artifact"]).resolve())})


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
        ok = (proof["seats"] == [0, 1] and not proof.get("judge_error")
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
            or not manifest["description_valid"] or not checked_release(manifest)):
        raise ValueError("请核对名称、描述、可见性、资源和项目检查结果")
    if release_status(args.folder, manifest)["created"]:
        raise ValueError("此提交包已有回执，请核对 status 或 audit")
    client = Session()
    if args.action == "storage":
        if not manifest.get("storage"):
            raise ValueError("上传需要已核对的存储资源")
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
    cli = argparse.ArgumentParser(description="登记成品、核验、管理存储和发布 Bot。线上变更默认只预览。")
    sub = cli.add_subparsers(dest="action", required=True)
    pack = sub.add_parser("prepare", help="在本地登记项目产物和发布目标")
    source = pack.add_mutually_exclusive_group(required=True)
    source.add_argument("--bundle", type=Path, help="项目生成的成品目录，含 build.json")
    source.add_argument("--source", type=Path, help="单文件源码")
    pack.add_argument("--game")
    pack.add_argument("--name")
    pack.add_argument("--from-release", type=Path, help="沿用旧发版目标、协议与可见性，锁定其复制 ID")
    pack.add_argument("--bot-id", type=object_id, help="手工指定更新目标时使用，与 --base-version-id 配套")
    pack.add_argument("--base-version-id", type=object_id, help="更新前已核实的复制 ID")
    pack.add_argument("--description", help="非空的公开描述，省略时用游戏名")
    pack.add_argument("--language", help="平台提交表单中的语言编号")
    pack.add_argument("--checked", action="store_true", help="确认独立单文件已由项目检查，只适用于 --source")
    pack.add_argument("--visibility", choices=["private", "public"])
    pack.add_argument("--simple-io", action="store_true", default=None)
    mode = pack.add_mutually_exclusive_group()
    mode.add_argument("--persistent", action="store_true", default=None)
    mode.add_argument("--single-run", dest="persistent", action="store_false", default=None)
    pack.add_argument("--out", required=True, type=Path)
    audit_cli = sub.add_parser("audit", help="匿名核对线上目标、回执和已有自测",
                               description="更新前需 phase=before_update 且 ready_for_update=true。存储版须另带 --download-dir 并核对 downloads=complete。")
    audit_cli.add_argument("folder", type=Path)
    audit_cli.add_argument("--author-id", required=True, type=object_id, help="预期作者的账号 ID")
    audit_cli.add_argument("--selftest", type=object_id, help="已完成的同版本自测 ID")
    audit_cli.add_argument("--pages", type=positive, default=1)
    audit_cli.add_argument("--before", type=object_id)
    audit_cli.add_argument("--download-dir", type=Path)
    check = sub.add_parser("verify", help="只核对本地文件和回读内容",
                           description="ready_to_submit 仅表示本地核验通过。更新已有 Bot 请再运行 audit。")
    check.add_argument("folder", type=Path)
    check.add_argument("--download-dir", type=Path, help="复核独立下载的存储文件")
    for cmd in (check, audit_cli):
        cmd.add_argument("--download-as", nargs=2, metavar=("NAME", "FILE"), action="append", default=[],
                         help="指定资源文件及其在独立回读目录中的实际文件名")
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
        return prepare(args)
    verified = verify(args.folder)
    if args.action == "status":
        return release_status(args.folder, verified)
    if args.action == "observe":
        return observe(args, verified)
    if args.action in ("verify", "audit"):
        if args.download_dir is not None:
            names = dict(args.download_as)
            expected = {Path(item["path"]).name for item in verified.get("storage", [])}
            if len(names) != len(args.download_as) or names.keys() - expected:
                raise ValueError("指定文件重复或不在资源清单中")
            verified = preflight(verified, verify_downloads(args.folder, args.download_dir, verified, names))
        elif args.download_as:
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
