"""Local router: any model of any account inside one Claude Code session.

Claude Code keeps its claude.ai login and sends every request here (ANTHROPIC_BASE_URL). Requests for
Claude models go on to Anthropic untouched, with that same login; the rest go to the account that has
the model, with its own key. So /model changes provider inside a session, an agent may use a model of
another provider than its parent, and login-gated features (Chrome, connectors, skills) stay on.
"""
import copy
import http.server
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parent))
import portable  # noqa: E402

ANTHROPIC = "https://api.anthropic.com"
# Sessions without the Claude login (--bare) send this and the account that pays, instead of a real token.
ACCOUNT = "Bearer csw/"
HOP_HEADERS = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
               "te", "trailer", "transfer-encoding", "upgrade", "host", "content-length"}
PLACEHOLDER = "DeferredToolPlaceholder"
# Betas whose request shapes for_others() rewrites into the plain Messages API.
TRANSLATED_BETAS = ("oauth-", "inline-tools-", "mid-conversation-tool-changes-", "advanced-tool-use-",
                    "advisor-tool-", "context-management-", "dangerous-tool-use-")


def for_others(payload):
    """Rewrite Anthropic-only request shapes into the Messages API that other providers implement.

    Tools declared halfway through the conversation move to the top-level list, tool search results
    become text, and system messages between turns become user text, as Claude Code itself does for
    a provider that rejects them (after several failed requests).
    """
    tools = {}

    def declare(tool):
        if isinstance(tool, dict) and tool.get("name") and tool["name"] != PLACEHOLDER:
            tools[tool["name"]] = {key: value for key, value in tool.items() if key != "defer_loading"}

    for tool in payload.get("tools") or []:
        declare(tool)
    messages = []
    for message in payload.get("messages") or []:
        role, content = message.get("role"), message.get("content")
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else list(content or [])
        kept = []
        for block in blocks:
            kind = block.get("type")
            if kind in ("tool_addition", "tool_removal"):
                tool = block.get("tool") or {}
                if kind == "tool_addition":
                    declare(tool.get("definition"))
                else:
                    tools.pop(tool.get("name") or (tool.get("definition") or {}).get("name"), None)
                continue
            if kind == "tool_result" and isinstance(block.get("content"), list):
                block = {**block, "content": [loaded(item, declare) for item in block["content"]]}
            if role == "system" and kind == "text":
                block = {"type": "text", "text": f"<system-reminder>\n{block['text']}\n</system-reminder>"}
            kept.append(block)
        role = "user" if role == "system" else role
        if not kept:
            continue
        if messages and messages[-1]["role"] == role == "user":
            messages[-1]["content"] += kept
        else:
            messages.append({"role": role, "content": kept})
    result = {key: value for key, value in payload.items() if key not in ("context_management", "safeguards")}
    result["messages"] = messages
    if tools:
        result["tools"] = list(tools.values())
    else:
        result.pop("tools", None)
        result.pop("tool_choice", None)
    return normalize_history(result)


def loaded(item, declare):
    """A tool search result: the tool itself travels in the top-level list."""
    if not isinstance(item, dict) or item.get("type") not in ("tool_reference", "tool_definition"):
        return item
    declare(item.get("definition"))
    name = item.get("tool_name") or item.get("name") or (item.get("definition") or {}).get("name")
    return {"type": "text", "text": f"Tool {name} is loaded: call it directly."}


def normalize_history(payload):
    """Keep records of an earlier provider that this one would reject as text, without inventing results.

    They are GLM's server-side tools, and tool calls that were interrupted before giving a result.
    """
    result = copy.deepcopy(payload)
    messages = result.get("messages", [])
    declared = {tool.get("name") for tool in result.get("tools", []) if isinstance(tool, dict)}
    assistant_results = {block.get("tool_use_id") for message in messages
                         if message.get("role") == "assistant" and isinstance(message.get("content"), list)
                         for block in message["content"] if block.get("type") == "tool_result"}
    legacy = set()
    for message in messages:
        if message.get("role") != "assistant" or not isinstance(message.get("content"), list):
            continue
        for block in message["content"]:
            historical_server = block.get("name") in ("analyze_image", "webReader") or block.get("id") in assistant_results
            if (isinstance(block.get("id"), str) and block["id"] and historical_server
                    and (block.get("type") == "server_tool_use"
                         or block.get("type") == "tool_use" and block.get("name") not in declared)):
                legacy.add(block.get("id"))

    groups = []
    for message in messages:
        content = message.get("content", [])
        blocks = content if isinstance(content, list) else [{"type": "text", "text": content}]
        if groups and groups[-1][0] == message.get("role"):
            groups[-1][1].extend(blocks)
        else:
            groups.append((message.get("role"), list(blocks)))
    recorded_results = {block.get("tool_use_id") for _role, blocks in groups
                        for block in blocks if block.get("type") == "tool_result"}
    last_assistant = max((index for index, (role, _blocks) in enumerate(groups) if role == "assistant"), default=-1)
    orphaned = set()
    for index, (role, blocks) in enumerate(groups):
        if role != "assistant":
            continue
        following = groups[index + 1][1] if index + 1 < len(groups) and groups[index + 1][0] == "user" else []
        interrupted = any(block.get("type") == "text" and block.get("text") in
                          ("[Request interrupted by user]", "[Request interrupted by user for tool use]")
                          for block in following)
        if index < last_assistant or interrupted:
            orphaned.update(block.get("id") for block in blocks if block.get("type") == "tool_use"
                            and isinstance(block.get("id"), str) and block["id"] not in recorded_results
                            and block["id"] not in legacy)

    for message in messages:
        blocks = message.get("content")
        if not isinstance(blocks, list):
            continue
        normalized = []
        for block in blocks:
            if block.get("type") in ("server_tool_use", "tool_use") and block.get("id") in legacy:
                normalized.append({"type": "text", "text": "[Historical GLM server tool: " + str(block.get("name")) + "]"})
            elif block.get("type") == "tool_result" and block.get("tool_use_id") in legacy:
                content = block.get("content", "")
                text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
                normalized.append({"type": "text", "text": "[Historical server-tool result]\n" + text})
            elif block.get("type") == "tool_use" and block.get("id") in orphaned:
                normalized.append({"type": "text", "text":
                                   "[Historical tool call. No execution result was recorded.]\n" +
                                   json.dumps(block, ensure_ascii=False)})
            else:
                normalized.append(block)
        message["content"] = normalized
    return result


def without_foreign_thinking(payload):
    """Reasoning written by another provider carries no valid Anthropic signature."""
    messages = []
    for message in payload.get("messages") or []:
        content = message.get("content")
        if message.get("role") == "assistant" and isinstance(content, list):
            content = [b for b in content if b.get("type") not in ("thinking", "redacted_thinking")]
            if not content:
                continue
        messages.append({**message, "content": content})
    return {**payload, "messages": messages}


def error_body(message, kind="invalid_request_error"):
    return json.dumps({"type": "error", "error": {"type": kind, "message": message}}, ensure_ascii=False).encode()


class RouterHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    key = ""  # first path segment: only sessions configured by csw know it
    route = staticmethod(lambda model, account=None, preferred=None: None)  # {"url", "token", "account"[, "model"]}, or None for Anthropic
    revive = staticmethod(lambda account: False)  # start a stopped local proxy; True if it is up now

    def log_message(self, _format, *_args):
        pass  # Do not log credentials, prompts, paths, or request bodies.

    def do_HEAD(self):
        self.forward()

    def do_GET(self):
        if self.key and self.path == f"/{self.key}/healthz":
            return self.answer(200, b'{"ok":true,"service":"csw-router"}')
        self.forward()

    do_POST = do_GET

    def answer(self, status, body):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def open(self, base, path, body, headers):
        request = urllib.request.Request(base + path, data=body, method=self.command)
        for name, value in headers.items():
            request.add_unredirected_header(name, value)  # a redirect does not take the login or the key elsewhere
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            return opener.open(request, timeout=3000)
        except urllib.error.HTTPError as error:
            return error  # Preserve the upstream status and error body.

    def forward(self):
        prefix, path = f"/{self.key}", self.path
        if not self.key or not (path == prefix or path.startswith(prefix + "/")):
            return self.answer(404, error_body("Not found", "not_found_error"))
        path = path[len(prefix):] or "/"
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 <= length <= 128 * 1024 * 1024:
                return self.answer(413, error_body("Request too large"))
            body = self.rfile.read(length) if length else None
            payload = None
            if body and urllib.parse.urlsplit(path).path.startswith("/v1/messages"):
                payload = json.loads(body)
            headers = {k: v for k, v in self.headers.items() if k.lower() not in (*HOP_HEADERS, "x-csw-account")}
            token = self.headers.get("Authorization") or ""
            account = token.removeprefix(ACCOUNT) if token.startswith(ACCOUNT) else None
            route = self.route(payload.get("model"), account, self.headers.get("X-Csw-Account")) if payload else None
            if route:
                self.to_other(route, path, payload, headers)
            elif account and payload:
                self.answer(400, error_body(f"csw: no existe la cuenta {account}"))
            elif account:
                self.answer(404, error_body("Not found", "not_found_error"))
            else:
                self.to_anthropic(path, body, payload, headers)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True
        except (OSError, ValueError, TypeError, AttributeError, KeyError) as error:
            self.close_connection = True
            print(json.dumps({"router_error": type(error).__name__}), flush=True)
            try:
                self.answer(502 if isinstance(error, OSError) else 400,
                            error_body(f"csw: no se pudo contactar con el proveedor ({type(error).__name__})", "api_error"))
            except OSError:
                pass

    def to_anthropic(self, path, body, payload, headers):
        response = self.open(ANTHROPIC, path, body, headers)
        if response.code == 400 and payload:
            detail = response.read()
            if b"signature" in detail and b"thinking" in detail:
                response = self.open(ANTHROPIC, path, json.dumps(without_foreign_thinking(payload)).encode(), headers)
            else:
                return self.relay(response, detail)
        self.relay(response)

    def to_other(self, route, path, payload, headers):
        headers = {k: v for k, v in headers.items() if k.lower() not in ("authorization", "x-api-key", "accept-encoding")}
        headers["Authorization"] = "Bearer " + route["token"]
        for name in [k for k in headers if k.lower() == "anthropic-beta"]:
            headers[name] = ",".join(b for b in headers[name].split(",") if not b.strip().startswith(TRANSLATED_BETAS))
        body = json.dumps(for_others({**payload, "model": route.get("model") or payload.get("model")}), ensure_ascii=False)
        body = body.encode("utf-8", "replace")  # a history may hold half an emoji
        try:
            response = self.open(route["url"], path, body, headers)
        except urllib.error.URLError:
            if not self.revive(route["account"]):
                raise
            response = self.open(route["url"], path, body, headers)
        if response.code < 400:
            return self.relay(response)
        detail = response.read()
        try:
            message = str(json.loads(detail)["error"]["message"])
        except (ValueError, KeyError, TypeError):
            message = detail.decode("utf-8", "replace")[:500]
        print(json.dumps({"account": route["account"], "status": response.code, "error": message[:500]}, ensure_ascii=False), flush=True)
        if response.code in (401, 403):
            # As a 401 Claude Code would take it for its own login and ask for /login.
            return self.answer(400, error_body(f"{route['account']}: sin acceso ({message}). Renuévalo con: csw login {route['account']}"))
        if response.code == 413:
            return self.answer(400, error_body("prompt is too long"))  # the wording that makes Claude Code compact
        self.relay(response, detail, own=False)

    def relay(self, response, data=None, own=True):
        with response:
            self.send_response(response.code)
            for key, value in response.headers.items():
                # Another provider's limits are not the Claude plan's.
                if key.lower() not in HOP_HEADERS and (own or not key.lower().startswith("anthropic-ratelimit")):
                    self.send_header(key, value)
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            if data is not None:
                self.wfile.write(data)
                return
            while True:
                chunk = response.read1(65536)
                if not chunk:
                    return
                self.wfile.write(chunk)
                self.wfile.flush()


class RouterServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128  # dozens of agents may connect at once; the default queues five
    # On Windows this option lets a second process listen on the same port, and take its requests.
    allow_reuse_address = os.name != "nt"

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], ConnectionError):  # a client that hung up is no error
            super().handle_error(request, client_address)


def serve(port, key, route, revive):
    handler = type("Handler", (RouterHandler,), {"key": key, "route": staticmethod(route), "revive": staticmethod(revive)})
    RouterServer(("127.0.0.1", port), handler).serve_forever()


def load_api():
    """The installed csw, as a module: it knows the accounts."""
    loader = importlib.machinery.SourceFileLoader("csw_api", str(portable.CSW_BIN))
    api = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(api)
    return api


def renew_models(api):
    while True:
        try:
            api.renew_models()
        except Exception as error:  # the lists can wait an hour; requests cannot stop
            print(json.dumps({"models_error": type(error).__name__}), flush=True)
        time.sleep(3600)


if __name__ == "__main__":
    api = load_api()
    threading.Thread(target=renew_models, args=(api,), daemon=True).start()
    serve(api.ROUTER_PORT, api.router_key(), api.route_model, api.revive_account)
