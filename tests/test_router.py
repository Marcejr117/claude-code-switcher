"""csw router. Local fake providers only; no account or network."""
import http.server
import json
import threading
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

import test_csw

csw = test_csw.csw
router = csw.support_module("router")


class Upstream(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
        status, answer = self.server.answers.pop(0) if self.server.answers else (200, b"data: hi\n\n")
        self.send_response(status)
        self.send_header("anthropic-ratelimit-unified-status", "rejected")
        self.end_headers()
        self.wfile.write(answer)


class RouterTest(unittest.TestCase):
    def serve(self, handler):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        server.seen, server.answers, server.url = [], [], f"http://127.0.0.1:{server.server_address[1]}"
        return server

    def setUp(self):
        self.anthropic, self.other = self.serve(Upstream), self.serve(Upstream)
        self.enterContext(patch.object(router, "ANTHROPIC", self.anthropic.url))
        self.enterContext(patch("builtins.print"))
        route = lambda model: {"url": self.other.url, "token": "other-key", "account": "codex:x"} if model == "gpt-x" else None
        self.router = self.serve(type("H", (router.RouterHandler,), {"key": "s3cret", "route": staticmethod(route)}))

    def post(self, payload, prefix="/s3cret", path="/v1/messages?beta=true"):
        body = json.dumps(payload, indent=1).encode()  # unusual spacing: proves the bytes are untouched
        request = urllib.request.Request(self.router.url + prefix + path, data=body, headers={
            "Authorization": "Bearer claude-login", "anthropic-beta": "oauth-2025-04-20,effort-2025-11-24,inline-tools-2026-09-15"})
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, dict(response.headers), response.read(), body
        except urllib.error.HTTPError as error:
            return error.code, dict(error.headers), error.read(), body

    def test_claude_requests_pass_untouched_with_the_login(self):
        status, headers, answer, sent = self.post({"model": "claude-opus-5-5", "messages": [], "safeguards": 1})
        path, seen, body = self.anthropic.seen[0]
        self.assertEqual((status, answer, path, body), (200, b"data: hi\n\n", "/v1/messages?beta=true", sent))
        self.assertEqual(seen["authorization"], "Bearer claude-login")
        self.assertIn("oauth-2025-04-20", seen["anthropic-beta"])
        self.assertIn("anthropic-ratelimit-unified-status", {k.lower() for k in headers})
        self.assertFalse(self.other.seen)

    def test_other_models_get_their_own_key_and_never_the_claude_login(self):
        self.post({"model": "gpt-x", "messages": [{"role": "user", "content": "hi"}], "safeguards": 1})
        _path, seen, body = self.other.seen[0]
        self.assertEqual(seen["authorization"], "Bearer other-key")
        self.assertNotIn("claude-login", json.dumps(seen))
        self.assertEqual(seen["anthropic-beta"], "effort-2025-11-24")
        self.assertNotIn("safeguards", json.loads(body))
        self.assertFalse(self.anthropic.seen)

    def test_without_the_secret_path_nothing_is_forwarded(self):
        for prefix in ("", "/wrong", "/s3cretX"):
            self.assertEqual(self.post({"model": "gpt-x", "messages": []}, prefix=prefix)[0], 404)
        self.assertFalse(self.other.seen or self.anthropic.seen)

    def test_foreign_reasoning_is_dropped_only_when_anthropic_rejects_it(self):
        payload = {"model": "claude-opus-5-5", "messages": [{"role": "assistant", "content": [
            {"type": "thinking", "thinking": "x", "signature": "other"}, {"type": "text", "text": "answer"}]}]}
        self.anthropic.answers = [(400, b'{"error":{"message":"Invalid `signature` in `thinking` block"}}')]
        self.assertEqual(self.post(payload)[0], 200)
        retried = json.loads(self.anthropic.seen[1][2])
        self.assertEqual(retried["messages"][0]["content"], [{"type": "text", "text": "answer"}])
        self.anthropic.answers = [(400, b'{"error":{"message":"other problem"}}')]
        status, _, answer, _ = self.post(payload)
        self.assertEqual((status, answer), (400, b'{"error":{"message":"other problem"}}'))
        self.assertEqual(len(self.anthropic.seen), 3)

    def test_errors_of_other_accounts_do_not_look_like_the_claude_login(self):
        self.other.answers = [(401, b'{"error":{"message":"expired"}}'), (413, b"{}"), (429, b'{"error":{"message":"slow down"}}')]
        payload = {"model": "gpt-x", "messages": []}
        status, _, answer, _ = self.post(payload)
        self.assertEqual(status, 400)
        self.assertIn("csw login codex:x", answer.decode())
        status, _, answer, _ = self.post(payload)
        self.assertEqual((status, json.loads(answer)["error"]["message"]), (400, "prompt is too long"))
        status, headers, _, _ = self.post(payload)
        self.assertEqual(status, 429)
        self.assertFalse(any(k.lower().startswith("anthropic-ratelimit") for k in headers))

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


class RoutedSessionsTest(unittest.TestCase):
    def setUp(self):
        test_csw.ProfilesTest.setUp(self)
        csw.switch("claude")
        self.calls = []
        self.enterContext(patch.object(csw, "systemctl", side_effect=lambda *a, **k: self.calls.append(a)))
        self.enterContext(patch.object(csw, "proxy_ready", return_value=True))
        self.enterContext(patch.object(csw, "authenticated", return_value=True))  # check_proxy itself is real
        self.enterContext(patch("builtins.print"))
        directory = csw.ROOT / "run-settings"
        directory.mkdir()
        self.snapshot = directory / "session-codex.json"
        csw.write_json(self.snapshot, {**self.proxy, "apiKeyHelper": ""})

    def test_on_offers_every_model_and_off_restores_everything(self):
        before, snapshot = csw.read_json(csw.LIVE), self.snapshot.read_bytes()
        csw.main(["router", "on"])
        live = csw.read_json(csw.LIVE)
        self.assertEqual(live["env"]["ANTHROPIC_BASE_URL"], csw.native_url())
        self.assertEqual(live["env"]["ANTHROPIC_AUTH_TOKEN"], "")
        self.assertEqual(csw.provider(live), "Claude sub")  # native: agents keep their model, no guards
        offered = [o["model"] for o in live["modelPicker"]["options"]]
        self.assertEqual(offered, ["gpt-5.6-sol", "deepseek-v4-pro[1m]"])
        self.assertFalse(live["modelPicker"]["replaceBuiltInOptions"])
        moved = csw.read_json(self.snapshot)  # a session created on Codex can now change provider too
        self.assertEqual((moved["env"]["ANTHROPIC_BASE_URL"], moved["env"]["ANTHROPIC_AUTH_TOKEN"], moved["model"]),
                         (csw.native_url(), "", "gpt-5.6-sol"))
        self.assertIn(("enable", csw.ROUTER_UNIT), self.calls)
        csw.main(["router", "off"])
        self.assertEqual(csw.read_json(csw.LIVE), before)
        self.assertEqual(self.snapshot.read_bytes(), snapshot)
        self.assertEqual(csw.native_url(), "https://api.anthropic.com")

    def test_models_are_routed_to_their_account(self):
        csw.main(["router", "on"])
        self.assertIsNone(csw.route_model("claude-opus-5-5"))
        self.assertIsNone(csw.route_model("unknown"))
        self.assertEqual(csw.route_model("deepseek-v4-pro")["token"], "test-deepseek-key")
        self.assertEqual(csw.route_model("gpt-5.6-sol-fast")["account"], "codex")
        live = csw.read_json(csw.LIVE)
        self.assertEqual(csw.normalize_model("deepseek-v4-pro", live), "deepseek-v4-pro[1m]")
        with self.assertRaises(ValueError):
            csw.normalize_model("gpt-nonexistent", live)

    def test_choosing_another_account_only_changes_the_starting_model(self):
        csw.main(["router", "on"])
        profile = csw.resolve("deepseek").read_bytes()
        csw.switch("deepseek")
        self.assertEqual(csw.read_json(csw.LIVE)["model"], "deepseek-v4-pro[1m]")
        self.assertEqual((csw.read_json(csw.LIVE)["env"]["ANTHROPIC_BASE_URL"], csw.active()), (csw.native_url(), csw.ALIASES["claude"]))
        self.assertEqual(csw.resolve("deepseek").read_bytes(), profile)
        csw.main(["router", "off"])
        self.assertEqual(csw.read_json(csw.LIVE)["model"], "default")  # Claude alone does not have that model

    def test_run_starts_native_on_that_model_but_bare_goes_direct(self):
        csw.main(["router", "on"])
        def settings(*args):
            with patch.object(csw, "run_child", return_value=0) as call:
                csw.run_claude(list(args))
            command = call.call_args.args[0]
            return command, csw.read_json(csw.Path(command[command.index("--settings") + 1]))
        command, data = settings("codex", "--", "-p", "x")
        self.assertEqual((data["env"]["ANTHROPIC_BASE_URL"], data["model"]), (csw.native_url(), "gpt-5.6-sol"))
        self.assertFalse(any(a.startswith("--mcp-config") for a in command))  # the built-in browser is on
        _, data = settings("deepseek", "--", "--bare", "-p", "x")
        self.assertEqual(data["env"]["ANTHROPIC_AUTH_TOKEN"], "test-deepseek-key")

    def test_claude_account_keeps_working_with_the_router_on(self):
        csw.main(["router", "on"])
        csw.main(["router", "on"])  # again, now from a live configuration that points to the router
        csw.switch("claude")
        with patch.object(csw, "run_child", return_value=0) as call:
            self.assertEqual(csw.run_claude(["claude", "--chrome"]), 0)
        self.assertEqual(call.call_args.args[0][-1], "--chrome")
        with patch.object(csw.subprocess, "call", return_value=0):
            self.assertEqual(csw.main(["login", "claude"]), 0)
        with patch.object(csw, "ensure_router", return_value=False), self.assertRaisesRegex(ValueError, "router restart"):
            csw.run_claude(["claude"])

    def test_a_router_that_does_not_start_changes_nothing(self):
        before = csw.LIVE.read_bytes()
        with patch.object(csw, "ensure_router", return_value=False), self.assertRaisesRegex(ValueError, "no se ha cambiado nada"):
            csw.main(["router", "on"])
        self.assertEqual((csw.LIVE.read_bytes(), csw.router_key()), (before, ""))


if __name__ == "__main__":
    unittest.main()
