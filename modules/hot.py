"""Whether a session is working, and which accounts and models it may move to.

shared.py guards the switches of settings.json with this, and ui.py picks accounts with it.
"""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import portable  # noqa: E402

LABELS = {"Codex": "OpenAI / Codex", "Claude sub": "Claude / Max", "Cursor": "Cursor",
          "GLM": "GLM", "DeepSeek": "DeepSeek", "OrcaRouter": "OrcaRouter"}
ORDER = list(LABELS)


def process_identity(pid):
    return portable.process_start(pid)


def running(state):
    owner_alive = (state.get("owner_start") is not None
                   and process_identity(state.get("owner_pid")) == state.get("owner_start"))
    child_alive = (state.get("claude_start") is not None
                   and process_identity(state.get("claude_pid")) == state.get("claude_start"))
    return state.get("status") == "running" and (owner_alive or child_alive)


def goal_active(state):
    """Read native goal lifecycle receipts, not the per-turn Stop/busy flag.

    A met=true sentinel is a clear (including clear-after-error), not necessarily
    achievement. Sidechain receipts and goal-like text in messages do not count.
    Called only when changing provider/model, not for each model request.
    """
    filename = state.get("transcript_path")
    if not filename:
        if state.get("prompt_seen"):
            raise ValueError("No se puede comprobar el goal de esta sesión; cambio bloqueado")
        return False
    transcript = Path(filename)
    if transcript.suffix != ".jsonl":
        raise ValueError("Registro de sesión no reconocido; no se puede comprobar el goal")
    active = False
    try:
        with transcript.open("rb") as stream:
            for line in stream:
                if not line.strip():
                    continue
                if not line.endswith(b"\n"):
                    raise ValueError("El registro del goal se está actualizando; espera y vuelve a intentarlo")
                if b'"goal_status"' not in line:
                    continue
                record = json.loads(line)
                if record.get("type") != "attachment" or record.get("isSidechain"):
                    continue
                status = record.get("attachment", {})
                if status.get("type") != "goal_status":
                    continue
                if not isinstance(status.get("met"), bool):
                    raise ValueError("Estado del goal no reconocido; cambio bloqueado")
                active = not status["met"] and not status.get("failed", False)
    except FileNotFoundError:
        if state.get("prompt_seen") is False:
            return False  # A newly opened session can have no transcript yet.
        raise ValueError("Falta el registro para comprobar el goal; cambio bloqueado") from None
    except OSError:
        raise ValueError("No se puede leer el registro del goal; cambio bloqueado") from None
    return active


def _clear_interrupted_turn(state):
    """Cancellation can skip Stop; trust only the latest native turn receipt."""
    filename = state.get("transcript_path")
    if not state.get("busy") or not isinstance(filename, str) or not filename.endswith(".jsonl"):
        return False
    try:
        with Path(filename).open("rb") as stream:
            stream.seek(0, os.SEEK_END)
            offset = max(0, stream.tell() - 1024 * 1024)
            stream.seek(offset)
            if offset:
                stream.readline()  # The bounded tail can start inside a record.
            tail = stream.read()
        if not tail.endswith(b"\n"):
            return False  # A partial append cannot establish an idle session.
        for line in reversed(tail.splitlines()):
            if not line.strip():
                continue
            record = json.loads(line)
            if not isinstance(record, dict):
                return False
            if record.get("isSidechain") or record.get("isMeta") or record.get("agentId"):
                continue
            if record.get("type") not in ("user", "assistant"):
                continue
            message = record.get("message", {})
            if record["type"] != "user" or not isinstance(message, dict) or message.get("role") != "user":
                return False
            content = message.get("content")
            if isinstance(content, list) and len(content) == 1 and isinstance(content[0], dict):
                content = content[0].get("text") if content[0].get("type") == "text" else None
            if content not in ("[Request interrupted by user]", "[Request interrupted by user for tool use]"):
                return False
            receipt = datetime.fromisoformat(record["timestamp"].replace("Z", "+00:00"))
            if receipt.tzinfo is None:
                return False
            started = state.get("busy_since")
            if started is not None and (not isinstance(started, (int, float)) or not receipt.timestamp() >= started):
                return False  # UserPromptSubmit runs before its transcript append.
            state["busy"] = False
            state.pop("busy_since", None)
            return True
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return False
    return False


def _workflow_agent_states(state, pending):
    """Workflow has its own journal; failed workers can skip SubagentStop."""
    transcript = Path(state["transcript_path"])
    directory = transcript.parent / transcript.stem / "subagents/workflows"
    states = {}
    try:
        for journal in directory.glob("*/journal.jsonl"):
            latest = {}
            with journal.open("rb") as stream:
                for line in stream:
                    if not line.endswith(b"\n"):
                        return {agent: ("unknown", None) for agent in pending}
                    row = json.loads(line)
                    if not isinstance(row, dict):
                        return {agent: ("unknown", None) for agent in pending}
                    agent = row.get("agentId")
                    if agent in pending:
                        latest[agent] = {"started": "running", "result": "completed",
                                         "failed": "failed"}.get(row.get("type"), "unknown")
            for agent, status in latest.items():
                ended = None
                if state.get("agents_started", {}).get(agent) is not None:
                    sidechain = journal.parent / f"agent-{agent}.jsonl"
                    try:
                        with sidechain.open("rb") as stream:
                            stream.seek(0, os.SEEK_END)
                            offset = max(0, stream.tell() - 1024 * 1024)
                            stream.seek(offset)
                            if offset:
                                stream.readline()
                            tail = stream.read()
                        if tail.endswith(b"\n"):
                            for line in reversed(tail.splitlines()):
                                row = json.loads(line)
                                if row.get("type") not in ("user", "assistant"):
                                    continue
                                receipt = datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00"))
                                ended = receipt.timestamp() if receipt.tzinfo else None
                                break
                    except (OSError, ValueError, TypeError, KeyError, AttributeError):
                        pass
                # Conflicting journals cannot establish that a worker is idle.
                if agent in states and states[agent][0] not in ("completed", "failed"):
                    continue
                states[agent] = (status, ended)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {agent: ("unknown", None) for agent in pending}
    return states


def _clear_finished_agents(state):
    """Reconcile missing SubagentStop from native task lifecycle receipts."""
    filename = state.get("transcript_path")
    agents = state.get("agents", [])
    starts = state.get("agents_started", {})
    if (not agents or not isinstance(agents, list) or not all(isinstance(agent, str) for agent in agents)
            or not isinstance(starts, dict) or not isinstance(filename, str) or not filename.endswith(".jsonl")):
        return False
    pending = set(agents)
    needles = [agent.encode() for agent in pending]
    latest = {}
    try:
        # An agent can finish hours before /model; a bounded tail would miss it.
        with Path(filename).open("rb") as stream:
            for line in stream:
                if not line.endswith(b"\n"):
                    return False
                if not any(needle in line for needle in needles):
                    continue
                record = json.loads(line)
                if (not isinstance(record, dict) or record.get("type") != "user"
                        or record.get("isSidechain") or record.get("agentId")):
                    continue
                message = record.get("message", {})
                if not isinstance(message, dict) or message.get("role") != "user":
                    continue
                result = record.get("toolUseResult")
                if isinstance(result, dict) and result.get("agentId") in pending:
                    agent, status = result["agentId"], result.get("status")
                elif (isinstance(result, dict) and isinstance(result.get("task"), dict)
                      and result["task"].get("task_id") in pending
                      and result.get("retrieval_status") in ("success", "timeout", "not_ready")):
                    agent = result["task"]["task_id"]
                    status = result["task"].get("status") if result["retrieval_status"] == "success" else "running"
                elif (record.get("origin") == {"kind": "task-notification"}
                      and record.get("promptSource") == "system"):
                    content = message.get("content")
                    if isinstance(content, list) and len(content) == 1 and isinstance(content[0], dict):
                        content = content[0].get("text") if content[0].get("type") == "text" else None
                    if not isinstance(content, str) or not content.lstrip().startswith("<task-notification>"):
                        continue
                    identifier = re.search(r"<task-id>([A-Za-z0-9_-]{1,100})</task-id>", content)
                    outcome = re.search(r"<status>([a-z_]+)</status>", content)
                    if not identifier or identifier[1] not in pending or not outcome:
                        continue
                    agent, status = identifier[1], outcome[1]
                else:
                    continue
                receipt = datetime.fromisoformat(record["timestamp"].replace("Z", "+00:00"))
                if receipt.tzinfo is None:
                    return False
                latest[agent] = (status, receipt.timestamp())
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return False
    # An agent started by another agent reports to its parent, never to this transcript.
    # Claude marks every finished agent in its subagents/<id>.meta.json.
    # A later "still running" receipt (a queued message, a background tool call) does not outlive it.
    for agent in pending - {a for a, (status, _) in latest.items() if status in ("completed", "failed", "killed")}:
        meta = Path(filename[:-len(".jsonl")]) / "subagents" / f"agent-{agent}.meta.json"
        try:
            if json.loads(meta.read_text(encoding="utf-8")).get("finished") is True:
                latest[agent] = ("completed", meta.stat().st_mtime)
        except (OSError, ValueError, AttributeError):
            continue
    for agent, (status, ended) in _workflow_agent_states(state, pending).items():
        if (status not in ("completed", "failed") or agent not in latest
                or ended is not None and ended >= latest[agent][1]):
            latest[agent] = (status, ended)
    finished = set()
    for agent, (status, ended) in latest.items():
        started = starts.get(agent)
        if (status in ("completed", "failed", "killed")
                and (started is None or isinstance(started, (int, float))
                     and isinstance(ended, (int, float)) and ended >= started)):
            finished.add(agent)
    if not finished:
        return False
    state["agents"] = [agent for agent in agents if agent not in finished]
    for agent in finished:
        starts.pop(agent, None)
    if not starts:
        state.pop("agents_started", None)
    return True


def _clear_idle_job(state):
    """Background sessions publish their own state: idle with nothing in flight is authoritative.

    A turn whose request fails at once can end without Stop or StopFailure, which left the
    session marked busy and /model blocked for good.
    """
    filename = state.get("transcript_path")
    if not (state.get("busy") or state.get("agents")) or not isinstance(filename, str) or not filename.endswith(".jsonl"):
        return False
    transcript = Path(filename)
    try:
        jobs = transcript.parents[2] / "jobs"  # named by the short id (daemonShort)
        job = json.loads(next(p for p in (jobs / transcript.stem[:8] / "state.json", jobs / transcript.stem / "state.json")
                              if p.is_file()).read_text(encoding="utf-8"))
        flight = job.get("inFlight") or {}
        updated = datetime.fromisoformat(job["updatedAt"].replace("Z", "+00:00")).timestamp()
    except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, StopIteration):
        return False
    started = max([state.get("busy_since") or 0, *(state.get("agents_started") or {}).values()])
    if job.get("tempo") != "idle" or flight.get("tasks") != 0 or flight.get("queued") != 0 or updated < started:
        return False
    state.update(busy=False, agents=[])
    state.pop("busy_since", None)
    state.pop("agents_started", None)
    return True


def ensure_model_switch_idle(state):
    _clear_idle_job(state)
    _clear_interrupted_turn(state)
    if not state.get("busy"):
        _clear_finished_agents(state)
    if state.get("busy") or state.get("agents"):
        raise ValueError("Claude o sus subagentes están trabajando; espera a que terminen")


def ensure_switch_idle(state):
    ensure_model_switch_idle(state)
    if goal_active(state):
        raise ValueError("Hay un goal activo. Puedes cambiar de modelo con /model entre turnos; para cambiar de proveedor o cuenta, espera a que finalice o usa /goal clear")


def choose_number(title, rows, back=False, cancel_label="Cancelar"):
    if not rows:
        print("No hay opciones disponibles.")
        return None
    while True:
        print("\n" + title)
        for index, (label, _) in enumerate(rows, 1):
            print(f"  {index}. {label}")
        print(f"  0. {cancel_label}" + (" · b. Volver a proveedores" if back else ""))
        choice = input("Elige un número (Enter = cancelar): ").strip().lower()
        if choice in ("", "q", "0"):
            return None
        if back and choice == "b":
            return "back"
        if choice.isdecimal() and 0 < int(choice) <= len(rows):
            return rows[int(choice) - 1][1]
        print("Elige un número de la lista.")


def choose_profile(api, allowed=None):
    groups = {}
    for filename in api.profiles():
        path = api.ROOT / filename
        target = api.selected_data(path)
        backend = api.provider(target)
        if backend in LABELS and (allowed is None or backend in allowed):
            groups.setdefault(backend, []).append(path)
    if not groups:
        print("No hay cuentas de esos proveedores. Añade una desde csw → Mis cuentas.")
        return None
    labels = api.names()
    while True:
        backend = choose_number("PASO 1/2 · ¿Qué proveedor quieres usar?", [
            (f"{LABELS[key]} ({len(groups[key])} cuenta{'s' if len(groups[key]) != 1 else ''})", key) for key in ORDER if key in groups
        ])
        if backend is None:
            return None
        profile = choose_number(f"PASO 2/2 · {LABELS[backend]} · ¿Qué cuenta?", [
            (f"{labels.get(path.name, api.profile_label(path))} [{api.profile_label(path)}]"
             f" · modelo guardado: {api.effective_model(api.selected_data(path))}", path)
            for path in groups[backend]
        ], back=True)
        if profile != "back":
            return profile


def oauth_store(api, profile):
    return api.read_json(api.claude_store(profile) / ".credentials.json").get("claudeAiOauth", {})


def oauth_access(api, profile):
    try:
        data = oauth_store(api, profile)
        token, expires = data.get("accessToken"), data.get("expiresAt")
        if not isinstance(token, str) or not token or not isinstance(expires, (int, float)):
            raise ValueError("Falta una sesión OAuth válida")
        if expires <= (time.time() + 60) * 1000:
            raise ValueError("La sesión OAuth ha caducado o está a punto de caducar")
        return token
    except (OSError, ValueError) as error:
        raise ValueError(f"{error}. Renueva con csw login {api.profile_label(profile)}; no cierres Claude") from None


def model_allowed(api, model, target, catalog):
    if not isinstance(model, str) or not model:
        return False
    try:
        normalized = api.normalize_model(model, target)
    except ValueError:
        return False
    if api.provider(target) == "Claude sub":
        return True  # Native Claude applies account/model availability checks.
    normalized = re.sub(r"\[1m\]$", "", normalized)
    normalized = re.sub(r"^cursor-(plan|ask):", "cursor:", normalized)
    return normalized in {row["model"] for row in catalog}


if __name__ == "__main__":
    os.umask(0o077)
    try:
        api = load_api()
        if len(sys.argv) == 3 and sys.argv[1] == "hook":
            output = hook(api, sys.argv[2], json.load(sys.stdin))
            print(json.dumps(output))
        else:
            raise ValueError("Este módulo se usa mediante csw hot")
    except Exception as error:
        # All hook failures block instead of silently changing the wrong account.
        print(f"csw hot: {error}", file=sys.stderr)
        sys.exit(2)
