"""Find and open any Claude Code session from any folder."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import unicodedata

sys.path.insert(0, str(Path(__file__).resolve().parent))
import portable  # noqa: E402

CHUNK = 65536  # Claude keeps appending titles and the last prompt, so a transcript's tail names it


def _records(data):
    for line in data.decode("utf-8", "replace").splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue  # the chunk can cut a line
        if isinstance(record, dict):
            yield record


def describe(path):
    """Title, model and last folder of a transcript; None for headless runs and empty files."""
    info = {}
    with path.open("rb") as stream:
        stream.seek(max(0, path.stat().st_size - CHUNK))
        for record in _records(stream.read()):
            for key in ("entrypoint", "cwd", "aiTitle", "customTitle", "agentName", "lastPrompt"):
                if isinstance(record.get(key), str):
                    info[key] = record[key]
            message = record.get("message")
            model = message.get("model") if isinstance(message, dict) else None
            if isinstance(model, str) and model != "<synthetic>":
                info["model"] = model
    title = info.get("customTitle") or info.get("agentName") or info.get("aiTitle") or info.get("lastPrompt")
    if info.get("entrypoint") == "sdk-cli" or not (title or info.get("entrypoint")):
        return None
    title = title or "(sin título)"
    return {"id": path.stem, "path": path, "title": " ".join(title.split()), "model": info.get("model"),
            "cwd": info.get("cwd"), "used": path.stat().st_mtime}


def folder(row):
    """The folder a session belongs to. Its cwd moves with every cd; the project directory does not."""
    with row["path"].open("rb") as stream:
        folders = [r["cwd"] for r in _records(stream.read(CHUNK)) if isinstance(r.get("cwd"), str)]
    folders.append(row["cwd"] or "")
    for candidate in folders:
        if re.sub(r"[^A-Za-z0-9]", "-", candidate) == row["path"].parent.name and Path(candidate).is_dir():
            return candidate
    return next((c for c in reversed(folders) if c and Path(c).is_dir()), str(Path.home()))


def stores(api):
    """Claude directories with sessions: the main one and the isolated extra accounts."""
    return [api.ROOT, *sorted(p for p in (api.ROOT / "accounts/claude").glob("*") if (p / "projects").is_dir())]


def live(api):
    """{session id: its record} for the sessions whose process is running now."""
    found = {}
    for store in stores(api):
        for path in (store / "sessions").glob("*.json"):
            record = api.load_json(path)
            start = portable.process_start(record.get("pid"))
            if start and str(record.get("procStart")) == start and isinstance(record.get("sessionId"), str):
                found[record["sessionId"]] = {**record, "store": store}
    return found


def sessions(api):
    """Every interactive session of every folder and account, most recent first."""
    rows = {}
    running = live(api)
    for store in stores(api):
        for path in (store / "projects").glob("*/*.jsonl"):
            if not re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", path.stem):
                continue  # Claude's own leftovers, such as <id>.orphaned-…
            try:
                row = describe(path)
            except OSError:
                continue
            if row and (row["id"] not in rows or row["used"] > rows[row["id"]]["used"]):
                rows[row["id"]] = {**row, "store": store, "live": running.get(row["id"])}
    return sorted(rows.values(), key=lambda row: row["used"], reverse=True)


def _plain(text):
    return "".join(c for c in unicodedata.normalize("NFD", text.lower()) if not unicodedata.combining(c))


def matching(rows, query):
    """By id (or its beginning), exact name, or all the words of the query."""
    query = _plain(query.strip())
    if re.fullmatch(r"[0-9a-f-]{6,36}", query):
        found = [row for row in rows if row["id"].startswith(query)]
        if found:
            return found
    exact = [row for row in rows if _plain(row["title"]) == query]
    return exact or [row for row in rows if all(word in _plain(row["title"]) for word in query.split())]


def show(rows):
    for number, row in enumerate(rows, 1):
        state = "" if not row["live"] else "abierta" if row["live"].get("kind") == "interactive" else "2.º plano"
        print(f"{number:>3}  {row['id'][:8]}  {time.strftime('%d/%m %H:%M', time.localtime(row['used']))}  "
              f"{state:<9}  {row['title'][:60]}")


def choose(api, query):
    rows = sessions(api)
    if query:
        rows = matching(rows, query)
        if not rows:
            raise ValueError(f"Ninguna sesión coincide con «{query}». Todas: csw sessions")
        if len(rows) == 1:
            return rows[0]
    rows = rows[:20]
    show(rows)
    if not sys.stdin.isatty():
        raise ValueError("Indica una sola sesión: csw open <id o nombre>")
    while True:
        answer = input("Número, id o nombre (vacío = cancelar): ").strip()
        if not answer:
            return None
        if answer.isdecimal() and 1 <= int(answer) <= len(rows):
            return rows[int(answer) - 1]
        found = matching(sessions(api), answer)
        if len(found) == 1:
            return found[0]
        print("No hay ninguna así." if not found else f"Coinciden {len(found)}; afina o usa su número.")


def adopt(api, row, store):
    """Bring a session into the store of the account that will resume it (isolated accounts have their own)."""
    if row["store"] == store:
        return
    target = store / "projects" / row["path"].parent.name / row["path"].name
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if target.exists():
        target.replace(target.with_name(target.name + ".anterior"))
    shutil.copy2(row["path"], target)
    extras = row["path"].with_suffix("")  # subagents and saved tool results
    if extras.is_dir():
        shutil.copytree(extras, target.with_suffix(""), dirs_exist_ok=True)


def open_with(api, row, path, extra):
    """Resume a session on a given account, whatever is selected and whichever it last ran on.

    From the session list Claude Code refuses this ("No LLM gateway"): a background session is
    tied to the provider of the settings it was created with.
    """
    label = api.profile_label(path)
    print(f"Abriendo «{row['title']}» en {Path.cwd()} con {label}")
    if not any(arg == "--model" or arg.startswith("--model=") for arg in extra):
        target = api.selected_data(path)
        api.configure_model_picker(target, path)
        offered = api.shared_module().catalog(target)
        allowed = lambda model: api.hot_module().model_allowed(api, model, target, offered)
        default = api.effective_model(target)
        model = next((m for m in (row["model"], default) if m and allowed(m)), offered[0]["model"] if offered else default)
        if model != row["model"]:
            print(f"Usaba {row['model']}; sigue con {model}." if row["model"] else f"Modelo: {model}.")
        extra = ["--model", model, *extra]
    return api.run_claude([label, "--", "--resume", row["id"], *extra])


def open_session(api, args):
    stop = "--stop" in args
    args = [arg for arg in args if arg != "--stop"]
    account = None
    if "--with" in args:
        index = args.index("--with")
        if index + 1 >= len(args):
            raise ValueError("Indica la cuenta: csw open <sesión> --with <cuenta>")
        account = api.resolve(args[index + 1])
        del args[index:index + 2]
    split = next((i for i, arg in enumerate(args) if arg.startswith("-")), len(args))
    query, extra = " ".join(args[:split]), [arg for arg in args[split:] if arg != "--"]
    row = choose(api, query)
    if row is None:
        return 0
    record = row["live"]
    if record and record.get("kind") == "interactive" and "--fork-session" not in extra:
        raise ValueError(f"«{row['title']}» ya está abierta en otra terminal (proceso {record['pid']}). "
                         "Usa esa ventana, o añade --fork-session para abrir una copia")
    if record and record.get("kind") != "interactive" and "--fork-session" not in extra:
        short = str(record.get("jobId") or row["id"][:8])
        environment = api.launch_environment()
        if record["store"] != api.ROOT:
            environment["CLAUDE_CONFIG_DIR"] = str(record["store"])
        if account and not stop:
            raise ValueError(f"«{row['title']}» está abierta en segundo plano con la cuenta con la que arrancó. "
                             "Añade --stop para pararla y abrirla aquí con la otra")
        if not stop:
            print(f"«{row['title']}» sigue en segundo plano: me conecto a ella. "
                  f"Si no termina de abrir: csw open {row['id'][:8]} --stop")
            return api.exec_claude(api.CLAUDE_BIN, [api.CLAUDE_BIN, "attach", short], environment)
        if subprocess.call([api.CLAUDE_BIN, "stop", short], env=environment):
            raise ValueError("No se pudo parar la sesión en segundo plano; no se abre para no duplicarla")
    home = folder(row)
    adopt(api, row, api.claude_store(account) if account else api.ROOT)
    os.chdir(home)
    if account:
        return open_with(api, row, account, extra)
    settings = api.read_json(api.LIVE)
    known = api.hot_module().model_allowed(api, row["model"], settings, api.shared_module().catalog(settings))
    print(f"Abriendo «{row['title']}» en {home}")
    if row["model"] and not known:
        print(f"Usaba {row['model']}; sigue con {api.effective_model(settings)}, de la cuenta seleccionada.")
    return api.launch_claude(["--resume", row["id"], *extra], keep_model=known or not row["model"])


def main(api, args):
    if args[0] == "sessions":
        rows = sessions(api)
        show(matching(rows, " ".join(args[1:])) if args[1:] else rows[:40])
        print("Abrir una: csw open <id o nombre>")
        return 0
    return open_session(api, args[1:])
