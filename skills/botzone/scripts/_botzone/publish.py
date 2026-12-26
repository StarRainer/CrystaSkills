"""Preview and verify a single source submission. Never retry a pending write."""

import hashlib
import re
import secrets
from pathlib import Path

from . import object_id, previews, session
from .bots import check_listing, inventory
from .forms import BOT_SWITCHES, Rejected, bot_switches, multipart, result, verify_switch
from .bot_receipt import receipt as read_receipt
from .bot_forms import CreateForm, matching
from .bot_write import check_ladder, check_target, locked_target, pending
from .session import Uncertain
from .writes import bot_directory, ensure_available, exclusive, persist, save_pending, write_options
from . import bot_recovery
from .versions import public_bot

LIMIT = 4 * 1024 * 1024
REQUIRED = {"id", "name", "game", "source", "code", "description", "extension", *BOT_SWITCHES}


def arguments(sub):
    for action, label in (("create", "Create a Bot"), ("publish", "Publish a new version of your Bot")):
        command = sub.add_parser(action, help=label + " (preview by default)", allow_abbrev=False,
                                 description=label + ". Review the preview, then add --apply ACCOUNT_ID to the "
                                                     "same command. If the outcome is unknown, use only "
                                                     "--reconcile.")
        if action == "create":
            command.add_argument("game", help="Game name from the Botzone form")
            command.add_argument("name", help="Bot name (3 to 18 characters)")
            command.add_argument("language", help="Botzone compiler ID, such as cpp17")
            command.add_argument("protocol", choices=("simple", "json"))
            command.add_argument("--persistent", action="store_true",
                                 help="Enable persistent execution (default is normal execution)")
        else:
            command.add_argument("bot_id", type=object_id)
        command.add_argument("source", type=Path,
                             help="Reviewed UTF-8 source file. For reconciliation, use the original path even if "
                                  "the file is gone.")
        command.add_argument("--description",
                             help="Defaults to the game name for a new Bot or the current description for an update")
        command.add_argument("--public", action="store_true",
                             help="Explicitly authorize public source. Publishing a version does not change visibility.")
        write_options(command)
    check = sub.add_parser("check", help="Check creation requirements and name conflicts without submitting",
                           allow_abbrev=False)
    check.add_argument("game", help="Game name from the Bot creation form")
    check.add_argument("name", help="Proposed Bot name")
    check.add_argument("language", nargs="?", help="Provide this with the protocol and source to check the complete plan")
    check.add_argument("protocol", nargs="?", choices=("simple", "json"))
    check.add_argument("source", nargs="?", type=Path)
    check.add_argument("--description")
    check.add_argument("--persistent", action="store_true")
    check.add_argument("--public", action="store_true", help="Check plans for public source without submitting")
    sub.add_parser("pending", help="List pending Bot and ladder operations for the current account")
    repair = sub.add_parser("repair", allow_abbrev=False,
                            help="Verify a submission or repair confirmed runtime differences after creation")
    repair.add_argument("operation_id", help="operation_id from bot.py pending")
    repair.add_argument("confirmation", nargs="?",
                        help="Separately approved confirmation code, only when keeping the source public")
    write_options(repair)


def read_source(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("Provide one prepared source file. Directories and links are not accepted.")
    with path.open("rb") as stream:
        data = stream.read(LIMIT + 1)
    if len(data) > LIMIT or b"\0" in data or not data.decode("utf-8-sig").strip():
        raise ValueError("The source is empty, contains binary data or exceeds 4 MiB.")
    return data


def create_checks(form, bots, args):
    rows = form.games.get(args.game.strip().casefold(), [])
    game_id, simple = rows[0] if len(rows) == 1 else (None, None)
    name = args.name.strip()
    conflicts = matching(bots, game_id, name) if game_id else []
    switches = {}
    for key, label in BOT_SWITCHES.items():
        try:
            verify_switch(key, form.switches.get(key, {}))
            switches[label] = True
        except ValueError:
            switches[label] = False
    compilers = sorted(c for c in form.compilers if re.fullmatch(r"[a-zA-Z0-9_+-]{1,16}", c))
    description = (args.description if args.description is not None else args.game).strip()
    checks = dict(form=REQUIRED <= form.fields and not form.unavailable, game=bool(game_id),
                  name_length=3 <= len(name) <= 18, name_available=not conflicts if game_id else None,
                  description=1 <= len(description) <= 100, switches=all(switches.values()),
                  language=args.language in compilers if args.language else None,
                  protocol=(args.protocol != "simple" or simple is True) if args.protocol else None)
    return dict(game_id=game_id, language_ids=compilers, supports_simple_io=simple,
                controls=switches, conflicts=conflicts, checks=checks)


def preflight(client, args):
    """Report independent blockers, including those hidden by an existing name."""
    html = client.html("/mybots")
    account = client.identity(html)["account_id"]
    form = CreateForm()
    form.feed(html)
    form.close()
    result = create_checks(form, inventory(html), args)
    checks = result["checks"]
    checks["account"] = True
    check_ladder(account, None)
    game_id, name = result["game_id"], args.name.strip()
    folder = bot_directory(account)
    checks["no_pending"] = None
    if game_id:
        with exclusive(folder):
            try:
                ensure_available(folder, account, None, game_id, name)
                for bot_id in result["conflicts"]:
                    ensure_available(folder, account, bot_id, game_id, name)
                    check_ladder(account, bot_id)
                checks["no_pending"] = True
            except Uncertain:
                checks["no_pending"] = False
    checks["source"] = None
    if args.source is not None:
        try:
            source = read_source(args.source)
        except (OSError, ValueError):
            checks["source"] = False
        else:
            result.update(bytes=len(source), sha256=hashlib.sha256(source).hexdigest())
            checks["source"] = True
    blockers = [key for key, ok in checks.items() if ok is False]
    complete = args.source is not None and all(value is not None for value in checks.values())
    return dict(result, action="check", account_id=account, game=args.game.strip(), name=name, dry_run=True,
                language=args.language, protocol=args.protocol, persistent=args.persistent, open_source=args.public,
                blockers=blockers, complete=complete, ready_to_create=complete and not blockers,
                only_name_conflict=complete and blockers == ["name_available"] and len(result["conflicts"]) == 1,
                ready_to_submit=False)


def target(html, args, account, source):
    form = CreateForm()
    form.feed(html)
    form.close()
    if not REQUIRED <= form.fields:
        raise ValueError("Could not recognize the Bot submission form.")
    if form.unavailable.intersection({"source", "id", "code", "description"}):
        raise ValueError("The source, target or description field is disabled. Submission stopped.")
    bots = inventory(html)
    if args.action == "create":
        report = create_checks(form, bots, args)
        if not all(report["checks"].values()):
            reasons = ", ".join(key for key, ok in report["checks"].items() if not ok)
            raise ValueError(f"Creation checks failed ({reasons}). Run bot.py check for details.")
        game_id = report["game_id"]
        game, name = args.game.strip(), args.name.strip()
        plan = dict(bot_id=None, game=game, game_id=game_id, name=name, language=args.language,
                    simple_io=args.protocol == "simple", persistent=args.persistent, open_source=args.public,
                    base_version_id=None, expected_version=0, description=game)
    else:
        if args.bot_id not in {b["bot_id"] for b in bots}:
            raise ValueError("The target is missing from your Bot list.")
        live = public_bot(args.bot_id)
        check_listing(bots, live)
        if (live["author_id"] != account or live["disabled"] is not False
                or matching(bots, live["game_id"], live["name"]) != [args.bot_id]):
            raise ValueError("The remote owner, game, name or version status does not match.")
        if args.public and not live["open_source"]:
            raise ValueError("Publishing a new version cannot make private source code public.")
        plan = {k: live[k] for k in ("bot_id", "game", "game_id", "name", "simple_io",
                                    "persistent", "open_source", "description")}
        plan.update(language=live["latest_extension"], base_version_id=live["version_id"],
                    base_description=live["description"],
                    expected_version=live["version"] + 1)
    if plan["language"] not in form.compilers or not re.fullmatch(r"[a-zA-Z0-9_+-]{1,16}", plan["language"]):
        raise ValueError("Could not identify the Botzone compiler ID.")
    if args.description is not None:
        plan["description"] = args.description.strip()
    if not plan["description"] or len(plan["description"]) > 100:
        raise ValueError("Use --description with 1 to 100 characters.")
    suffix = args.source.suffix
    filename = "submission" + (suffix if re.fullmatch(r"\.[A-Za-z0-9_-]{1,16}", suffix) else "")
    return dict(plan, action=args.action, account_id=account, filename=filename, bytes=len(source),
                sha256=hashlib.sha256(source).hexdigest())


def submission(plan, source):
    fields = dict(id=plan["bot_id"] or "", description=plan["description"], code="")
    if not plan["bot_id"]:
        fields.update(name=plan["name"], game=plan["game_id"], extension=plan["language"])
        fields.update(bot_switches(plan))
    return multipart(fields, "source", plan["filename"], source)


def reconcile(args, client, path, state, html):
    plan = state["plan"]
    if args.action == "create" and (args.language != plan["language"] or (args.protocol == "simple") != plan["simple_io"]
                                    or args.persistent != plan["persistent"] or args.public != plan["open_source"]):
        raise ValueError("Use the original creation arguments or look up the operation ID with bot.py pending.")
    if args.action != "repair":
        if args.description is not None and args.description.strip() != plan["description"]:
            raise ValueError("Check the original submission arguments.")
        if any(p != path and p.is_file() for p in path.parent.parent.glob("*/" + path.name)):
            raise ValueError("Multiple accounts have the same target. Use bot.py pending to identify the "
                             "operation and verify it by ID.")
    return dict(bot_recovery.confirm(client, path, state, html), reconciled=True)


def validate(args):
    if args.action == "repair" and args.confirmation and not args.apply:
        raise ValueError("A public-source confirmation code is valid only for an authorized submission.")
    if args.action == "check":
        if (args.language is not None or args.protocol is not None) and args.source is None:
            raise ValueError("For a full check, provide the language, protocol and source file together.")


def execute(args):
    if args.action == "check":
        return preflight(session.Session(), args)
    if args.action == "pending":
        return pending(session.Session())
    source = None if args.reconcile or args.action == "repair" else read_source(args.source)
    client = session.Session()
    with locked_target(client, args) as (account, path, state, html):
        if args.reconcile:
            return reconcile(args, client, path, state, html)
        if args.action == "repair":
            return bot_recovery.repair(client, args, path, state, html)
        preview = previews.Preview(path, account, args.action, previews.local_path(args.source),
                                   args.description, args.public, getattr(args, "language", None),
                                   getattr(args, "protocol", None), getattr(args, "persistent", None))
        if not args.apply:
            preview.begin()
        plan = target(html, args, account, source)
        check_target(path.parent, plan)
        if plan["open_source"] and not args.public:
            warning = ("This Bot's source is public. Obtain separate approval for public release, then preview "
                       "again with --public.")
            if args.apply:
                raise ValueError(warning)
            return dict(plan, dry_run=True, status="preview", ready_to_submit=False, warning=warning)
        if not args.apply:
            preview.save(plan)
            return dict(plan, dry_run=True, status="preview", ready_to_submit=True)
        if preview.take() != plan:
            raise ValueError("The source, target or settings have changed. Preview again.")
        body = submission(plan, source)
        previews.invalidate(path)
        state = save_pending(path, plan, operation_id="release-" + secrets.token_hex(12),
                             status="pending", phase="submit")
        try:
            data = result(client.fetch("/mybots/create", **body)[0])
            state.update(acknowledged=True, **read_receipt(data, plan))
            persist(path, state)
        except Rejected:
            path.unlink()
            raise
        except (ValueError, KeyError, TypeError, OSError, AttributeError, IndexError) as exc:
            bot_recovery.uncertain(path, state, exc, "submit")
        receipt = bot_recovery.confirm(client, path, state)
        return dict(receipt, has_warnings=bool(data.get("warnings")))
