"""csw router. Local fake providers only; no account or network."""
import http.server
import json
import socket
import threading
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

import test_csw

router = test_csw.csw.support_module("router")


class Upstream(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.server.seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
        status, answer = self.server.answers.pop(0) if self.server.answers else (200, b"data: hi\n\n")
        self.send_response(status)
        if status == 302:
            self.send_header("Location", answer.decode())
        self.send_header("anthropic-ratelimit-unified-status", "rejected")
        self.end_headers()
        self.wfile.write(answer)

    do_GET = do_POST


class RouterTest(unittest.TestCase):
    def serve(self, handler, server=http.server.ThreadingHTTPServer):
        server = server(("127.0.0.1", 0), handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        server.seen, server.answers, server.url = [], [], f"http://127.0.0.1:{server.server_address[1]}"
        return server

    def setUp(self):
        self.anthropic, self.other = self.serve(Upstream), self.serve(Upstream)
        self.enterContext(patch.object(router, "ANTHROPIC", self.anthropic.url))
        self.printed = self.enterContext(patch("builtins.print"))
        self.revived = []

        def route(model, account, preferred):
            self.preferred = preferred
            if account not in (None, "codex:x") or not account and model != "gpt-x":
                return None
            target = {"url": self.other.url, "token": "other-key", "account": "codex:x"}
            return {**target, "model": "gpt-x"} if model.startswith("claude-") else target
        self.router = self.serve(type("H", (router.RouterHandler,), {
            "key": "s3cret", "route": staticmethod(route), "revive": staticmethod(lambda account: self.revived.append(account))}),
            router.RouterServer)

    def send(self, payload, prefix="/s3cret", path="/v1/messages?beta=true", login="claude-login", **extra):
        body = json.dumps(payload, indent=1).encode() if payload is not None else None  # unusual spacing: proves the bytes are untouched
        request = urllib.request.Request(self.router.url + prefix + path, data=body, headers={
            "Authorization": "Bearer " + login, "anthropic-beta": "oauth-2025-04-20,effort-2025-11-24,inline-tools-2026-09-15", **extra})
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, dict(response.headers), response.read(), body
        except urllib.error.HTTPError as error:
            return error.code, dict(error.headers), error.read(), body

    def test_claude_requests_pass_untouched_with_the_login(self):
        status, headers, answer, sent = self.send({"model": "claude-opus-5-5", "messages": [], "safeguards": 1})
        path, seen, body = self.anthropic.seen[0]
        self.assertEqual((status, answer, path, body), (200, b"data: hi\n\n", "/v1/messages?beta=true", sent))
        self.assertEqual(seen["authorization"], "Bearer claude-login")
        self.assertIn("oauth-2025-04-20", seen["anthropic-beta"])
        self.assertIn("anthropic-ratelimit-unified-status", {k.lower() for k in headers})
        self.send(None, path="/api/oauth/profile")  # what is not a message also goes to Anthropic
        self.assertEqual(self.anthropic.seen[1][0], "/api/oauth/profile")
        self.assertFalse(self.other.seen)

    def test_other_models_get_their_own_key_and_never_the_claude_login(self):
        self.send({"model": "gpt-x", "messages": [{"role": "user", "content": "hi"}], "safeguards": 1}, **{"X-Api-Key": "claude-login"})
        _path, seen, body = self.other.seen[0]
        self.assertEqual(seen["authorization"], "Bearer other-key")
        self.assertNotIn("claude-login", json.dumps(seen))
        self.assertEqual(seen["anthropic-beta"], "effort-2025-11-24")
        self.assertNotIn("safeguards", json.loads(body))
        self.assertFalse(self.anthropic.seen)

    def test_a_session_without_the_login_never_leaves_the_account_it_names(self):
        for model, sent in (("gpt-x", "gpt-x"), ("claude-haiku-4-5", "gpt-x"), ("gpt-new", "gpt-new")):
            self.assertEqual(self.send({"model": model, "messages": []}, login="csw/codex:x")[0], 200)
            _path, seen, body = self.other.seen.pop()
            self.assertEqual((seen["authorization"], json.loads(body)["model"]), ("Bearer other-key", sent))
        status, _, answer, _ = self.send({"model": "gpt-x", "messages": []}, login="csw/codex:gone")
        self.assertEqual((status, json.loads(answer)["error"]["message"]), (400, "csw: no existe la cuenta codex:gone"))
        self.assertEqual(self.send(None, path="/api/oauth/profile", login="csw/codex:x")[0], 404)
        self.assertFalse(self.anthropic.seen or self.other.seen)

    def test_a_redirect_does_not_take_the_credentials_elsewhere(self):
        elsewhere = self.serve(Upstream)
        for model, target in (("gpt-x", self.other), ("claude-opus-5-5", self.anthropic)):
            target.answers = [(302, elsewhere.url.encode() + b"/x")]
            self.send({"model": model, "messages": []})
        self.assertEqual(len(elsewhere.seen), 2)
        self.assertNotRegex(json.dumps([headers for _, headers, _ in elsewhere.seen]), "other-key|claude-login")

    def test_half_an_emoji_in_the_history_is_no_error(self):
        status, *_ = self.send({"model": "gpt-x", "messages": [{"role": "user", "content": "cortado \ud83d, señor"}]})
        self.assertEqual(status, 200)
        self.assertIn("cortado ?, señor", self.other.seen[0][2].decode())

    def test_the_account_a_session_prefers_is_told_to_nobody_else(self):
        for model, target in (("gpt-x", self.other), ("claude-opus-5-5", self.anthropic)):
            self.send({"model": model, "messages": []}, **{"X-Csw-Account": "codex:x"})
            self.assertEqual(self.preferred, "codex:x")
            self.assertNotIn("x-csw-account", target.seen[0][1])

    def test_without_the_secret_path_nothing_is_forwarded(self):
        for prefix in ("", "/wrong", "/s3cretX"):
            self.assertEqual(self.send({"model": "gpt-x", "messages": []}, prefix=prefix)[0], 404)
            self.assertEqual(self.send(None, prefix=prefix, path="/healthz")[0], 404)  # not this router: csw starts its own
        self.assertEqual(self.send(None, path="/healthz")[0], 200)
        self.assertFalse(self.other.seen or self.anthropic.seen)

    def test_foreign_reasoning_is_dropped_only_when_anthropic_rejects_it(self):
        payload = {"model": "claude-opus-5-5", "messages": [{"role": "assistant", "content": [
            {"type": "thinking", "thinking": "x", "signature": "other"}, {"type": "text", "text": "answer"}]}]}
        self.anthropic.answers = [(400, b'{"error":{"message":"Invalid `signature` in `thinking` block"}}')]
        self.assertEqual(self.send(payload)[0], 200)
        retried = json.loads(self.anthropic.seen[1][2])
        self.assertEqual(retried["messages"][0]["content"], [{"type": "text", "text": "answer"}])
        self.anthropic.answers = [(400, b'{"error":{"message":"other problem"}}')]
        status, _, answer, _ = self.send(payload)
        self.assertEqual((status, answer), (400, b'{"error":{"message":"other problem"}}'))
        self.assertEqual(len(self.anthropic.seen), 3)

    def test_errors_of_other_accounts_do_not_look_like_the_claude_login(self):
        self.other.answers = [(401, b'{"error":{"message":"expired"}}'), (413, b"{}"), (429, b'{"error":{"message":"slow down"}}')]
        payload = {"model": "gpt-x", "messages": []}
        status, _, answer, _ = self.send(payload)
        self.assertEqual(status, 400)
        self.assertIn("csw login codex:x", answer.decode())
        status, _, answer, _ = self.send(payload)
        self.assertEqual((status, json.loads(answer)["error"]["message"]), (400, "prompt is too long"))
        status, headers, _, _ = self.send(payload)
        self.assertEqual(status, 429)
        self.assertFalse(any(k.lower().startswith("anthropic-ratelimit") for k in headers))

    def test_an_account_that_does_not_answer_is_revived_once_and_then_explained(self):
        self.other.shutdown()
        self.other.server_close()
        status, _, answer, _ = self.send({"model": "gpt-x", "messages": []})
        self.assertEqual((status, self.revived), (502, ["codex:x"]))
        self.assertIn("no se pudo contactar con el proveedor", answer.decode())
        logged = " ".join(str(call) for call in self.printed.call_args_list)
        self.assertNotIn("other-key", logged)
        self.assertNotIn("claude-login", logged)

    def test_a_second_router_cannot_take_the_port(self):
        with self.assertRaises(OSError):
            router.RouterServer(self.router.server_address, router.RouterHandler)

    def test_a_client_that_hangs_up_is_no_error(self):
        with socket.create_connection(self.router.server_address) as client:
            client.sendall(b"POST /s3cret/v1/messages HTTP/1.1\r\nContent-Length: 100\r\n\r\n{")
        self.assertEqual(self.send(None, path="/healthz")[0], 200)
        with patch.object(http.server.ThreadingHTTPServer, "handle_error") as shown:
            for error, times in ((ConnectionResetError, 0), (KeyError, 1)):
                try:
                    raise error
                except error:
                    self.router.handle_error(None, None)
                self.assertEqual(shown.call_count, times)


class TranslationTest(unittest.TestCase):
    """What other providers would reject, rewritten into the plain Messages API."""

    @staticmethod
    def blocks(payload):
        return [block for message in payload["messages"] if isinstance(message["content"], list) for block in message["content"]]

    def test_anthropic_only_shapes_become_the_plain_api(self):
        tool = lambda name, **extra: {"name": name, "input_schema": {"type": "object"}, **extra}
        result = router.for_others({
            "model": "gpt-x", "context_management": {}, "tools": [tool("Bash"), tool(router.PLACEHOLDER, defer_loading=True), tool("Old")],
            "messages": [
                {"role": "user", "content": "hi"},
                {"role": "system", "content": [{"type": "text", "text": "note"},
                    {"type": "tool_addition", "tool": {"type": "tool_definition", "definition": tool("mcp__a", defer_loading=True)}},
                    {"type": "tool_removal", "tool": {"type": "tool_reference", "name": "Old"}}]},
                {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "ToolSearch", "input": {}}]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": [
                    {"type": "tool_definition", "definition": tool("mcp__b")}, {"type": "tool_reference", "tool_name": "mcp__c"}]}]}]})
        self.assertEqual([t["name"] for t in result["tools"]], ["Bash", "mcp__a", "mcp__b"])
        self.assertNotIn("defer_loading", json.dumps(result))
        self.assertNotIn("context_management", result)
        self.assertEqual([m["role"] for m in result["messages"]], ["user", "assistant", "user"])
        self.assertIn("<system-reminder>\nnote", result["messages"][0]["content"][1]["text"])
        self.assertEqual({b["type"] for b in result["messages"][2]["content"][0]["content"]}, {"text"})

    def test_server_tools_of_glm_become_text_and_keep_their_result(self):
        def history(kind, name, **extra):
            return {"messages": [{"role": "user", "content": "look"}, {"role": "assistant", "content": [
                {"type": kind, "id": "old", "name": name, "input": {}},
                {"type": "tool_result", "tool_use_id": "old", "content": "A blue square."}]}, {"role": "user", "content": "go on"}], **extra}
        for kind, name in (("server_tool_use", "analyze_image"), ("tool_use", "webReader"), ("server_tool_use", "any_other")):
            with self.subTest(kind=kind, name=name):
                payload = history(kind, name)
                before = json.dumps(payload)
                result = router.normalize_history(payload)
                self.assertEqual({block["type"] for block in self.blocks(result)}, {"text"})
                self.assertIn("A blue square.", json.dumps(result))
                self.assertEqual(json.dumps(payload), before)  # the original is not touched
                self.assertEqual(router.normalize_history(result), result)
        mine = history("tool_use", "webReader", tools=[{"name": "webReader"}])  # a tool of this session with that name
        self.assertEqual(router.normalize_history(mine), mine)

    def test_an_interrupted_call_is_told_without_inventing_its_result(self):
        call = {"role": "assistant", "content": [{"type": "tool_use", "id": "old", "name": "Read", "input": {"file_path": "fixture.txt"}}]}
        for later in ([{"role": "user", "content": "go on"}, {"role": "assistant", "content": "later"}, {"role": "user", "content": "ok"}],
                      [{"role": "user", "content": "[Request interrupted by user]"}, {"role": "user", "content": "ok"}]):
            with self.subTest(later=later):
                block = self.blocks(router.normalize_history({"messages": [call, *later]}))[0]
                self.assertEqual(block["type"], "text")
                self.assertIn("No execution result was recorded", block["text"])
                self.assertIn("fixture.txt", block["text"])

    def test_the_calls_in_progress_and_normal_history_are_unchanged(self):
        use = lambda identifier: {"type": "tool_use", "id": identifier, "name": "Read", "input": {}}
        done = {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", "content": "OK"}]}
        for messages in ([{"role": "assistant", "content": [{"type": "thinking", "thinking": "x", "signature": "keep"}, use("a"),
                                                            {"type": "server_tool_use", "id": "s", "name": "web_search", "input": {}}]}, done],
                         [{"role": "assistant", "content": [use("a"), use("b")]}, done],  # b is still running
                         [{"role": "assistant", "content": [use("a")]}, {"role": "assistant", "content": "more"}, {"role": "user", "content": "x"}]):
            with self.subTest(messages=messages):
                self.assertEqual(router.normalize_history({"messages": messages}), {"messages": messages})


if __name__ == "__main__":
    unittest.main()
