"""csw itself. Temporary accounts only: no provider, login, service or program of this machine is touched."""
import concurrent.futures
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import urllib.error

CSW_PATH = os.environ.get("CSW_BIN", str(Path(__file__).resolve().parent.parent / "csw"))
loader = importlib.machinery.SourceFileLoader("csw", CSW_PATH)
csw = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(csw)

MINE = {"hooks": [{"type": "command", "command": "mine"}]}


class Accounts(unittest.TestCase):
    """Two Claude accounts, main in use, one of Codex and one of DeepSeek. The router is off."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="csw-test-")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        for name, value in {"ROOT": root, "LIVE": root / "settings.json", "CONFIG_ROOT": root / "proxy",
                            "CODEX_CONFIG": root / "config.toml", "CODEX_CATALOG": root / "models_cache.json"}.items():
            self.enterContext(patch.object(csw, name, value))
        self.enterContext(patch.dict(os.environ, {"ANTHROPIC_API_KEY": "of-this-shell", "CLAUDE_CONFIG_DIR": "/of/this/shell"}))
        self.services, self.router_up = [], False

        def systemctl(*args, **_):
            self.services.append(args)
            if args[-1] == csw.ROUTER_UNIT and (args[0] in ("start", "stop") or "--now" in args):
                self.router_up = args[0] in ("start", "enable")
                if self.router_up:
                    csw.update_settings()  # the real one does as soon as it starts, before csw goes on
        self.enterContext(patch.object(csw, "systemctl", side_effect=systemctl))
        self.enterContext(patch.object(csw, "answers", side_effect=lambda url, *_: self.router_up if str(csw.ROUTER_PORT) in url else True))
        self.enterContext(patch.object(csw, "authenticated", return_value=True))
        self.programs = self.enterContext(patch.object(csw.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "", "")))
        self.enterContext(patch.object(csw.urllib.request, "urlopen", side_effect=urllib.error.URLError("no network in tests")))

        csw.write_json(csw.LIVE, {"env": {"MY_VARIABLE": "kept"}, "model": "opus", "theme": "dark", "hooks": {"Stop": [MINE]}})
        self.account("CLAUDE.main", {"env": {}, "model": "opus"})
        self.account("CLAUDE.work", {"env": {}, "model": "sonnet"})
        self.account("CODEX.main", {"env": {"ANTHROPIC_BASE_URL": "http://127.0.0.1:18765", "ANTHROPIC_AUTH_TOKEN": "unused"},
                                    "model": "gpt-6"}, [("gpt-7", 872_000), ("gpt-6", 272_000)])
        self.account("DEEPSEEK.main", {"env": {"ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic",
                                               "ANTHROPIC_AUTH_TOKEN": "deepseek-key"}, "model": "deepseek-v4-pro[1m]"},
                     [("deepseek-v4-pro", 1_000_000), ("deepseek-flash", 1_000_000)])
        csw.atomic_write(root / ".claude-login", "settings.json.CLAUDE.main.bak\n")
        self.credentials(root, "main")
        self.credentials(root / "accounts/claude/work", "work")

    def account(self, name, data, models=()):
        path = csw.ROOT / f"settings.json.{name}.bak"
        csw.write_json(path, data)
        if models:
            csw.model_cache(path).parent.mkdir(exist_ok=True)
            csw.write_json(csw.model_cache(path), {"fetched_at": int(time.time()), "models": [
                {"model": model, "label": model.upper(), "window": window} for model, window in models]})
        return path

    @staticmethod
    def credentials(directory, name):
        directory.mkdir(parents=True, exist_ok=True)
        csw.write_json(directory / ".credentials.json", {"claudeAiOauth": {"accessToken": name, "refreshToken": name + "-refresh"}})
        csw.write_json(directory / ".claude.json", {"oauthAccount": {"emailAddress": name + "@example.invalid"}})

    def csw(self, *args, stdin=""):
        """Run a command. Returns (exit status, what it printed)."""
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output), patch.object(csw.sys, "stdin", io.StringIO(stdin)):
            status = csw.main(list(args))
        return status, output.getvalue()

    def opened(self, *args):
        """The Claude Code that a command opens: (arguments, environment)."""
        with patch.object(csw, "run_child", return_value=0) as child:
            self.assertEqual(self.csw(*args)[0], 0)
        command, environment = child.call_args.args[:2]
        self.assertEqual(command[0], csw.CLAUDE_BIN)
        return command[1:], environment

    @property
    def live(self):
        return csw.read_json(csw.LIVE)

    def login(self, directory=None):
        return csw.load_json((directory or csw.ROOT) / ".credentials.json")["claudeAiOauth"]["refreshToken"]


class NamesTest(Accounts):
    def test_an_account_is_found_by_number_name_or_the_part_only_one_has(self):
        for value in ("3", "codex:main", "codex", "CODEX"):
            self.assertEqual(csw.resolve(value).name, "settings.json.CODEX.main.bak")
        self.assertEqual(csw.profile_label(csw.resolve("work")), "claude:work")
        with self.assertRaisesRegex(ValueError, "claude:main, codex:main, deepseek:main"):
            csw.resolve("main")
        for value in ("0", "9", "nothing", "../settings.json", "settings.json"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "csw list"):
                csw.resolve(value)

    def test_only_account_files_count(self):
        before = csw.profiles()
        for name in ("settings.json.old", "settings.json.UNKNOWN.x.bak", "settings.json.CLAUDE.Bad Name.bak"):
            csw.write_json(csw.ROOT / name, {})
        self.assertEqual(csw.profiles(), before)

    def test_accounts_without_a_name_from_older_versions_still_work(self):
        path = self.account("DS", {"env": {"ANTHROPIC_MODEL": "deepseek-flash"}, "model": "sonnet"})
        self.assertEqual((csw.provider(path), csw.profile_label(path)), ("DeepSeek", "deepseek"))
        self.assertEqual((csw.resolve("deepseek"), csw.starting_model(path)), (path, "deepseek-flash"))

    def test_the_list_marks_where_new_sessions_start(self):
        self.assertRegex(self.csw("list")[1], r"(?m)^>  1  claude:main +opus$")
        self.csw("deepseek")
        listing = self.csw()[1]  # without a terminal, csw alone lists
        self.assertRegex(listing, r"(?m)^>  4  deepseek:main +deepseek-v4-pro\[1m\]$")
        self.assertRegex(listing, r"(?m)^   1  claude:main +opus$")
        self.assertIn("Los modelos de Claude van con claude:main", listing)

    def test_an_unknown_command_changes_nothing(self):
        before = csw.LIVE.read_bytes()
        for args in (["nonsense"], ["list", "x"], ["run", "nonsense"], ["add", "claude"], ["login", "codex", "--other"]):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.csw(*args)
        self.assertEqual(csw.LIVE.read_bytes(), before)


class ModelsTest(Accounts):
    def catalog(self, *models):
        csw.write_json(csw.CODEX_CATALOG, {"models": [
            {"slug": slug, "display_name": slug.upper(), "visibility": "list", "supported_in_api": True, **extra} for slug, extra in models]})

    def test_codex_offers_what_its_own_model_list_shows(self):
        self.catalog(("gpt-2", {"priority": 2, "context_window": 272_000, "max_context_window": 872_000}),
                     ("gpt-1", {"priority": 1, "context_window": 272_000}),
                     ("gpt-hidden", {"visibility": "hide"}), ("gpt-app-only", {"supported_in_api": False}), ("codex-review", {}))
        rows = csw.fetch_models(csw.resolve("codex"))
        self.assertEqual([(row["model"], row["label"], row["window"]) for row in rows],
                         [("gpt-1", "GPT-1", 272_000), ("gpt-2", "GPT-2", 272_000)])
        csw.CODEX_CONFIG.write_text("model_context_window = 1050000\n")  # each model gives what it can of that
        self.assertEqual([row["window"] for row in csw.fetch_models(csw.resolve("codex"))], [272_000, 872_000])

    def test_without_codex_cli_the_proxy_says_which_models_there_are(self):
        self.programs.return_value.stdout = "cursor: x\ncodex: gpt-1, other, gpt-2\n"
        self.assertEqual([row["model"] for row in csw.fetch_models(csw.resolve("codex"))], ["gpt-1", "gpt-2"])

    def test_the_list_is_kept_an_hour_and_when_the_provider_fails(self):
        path = csw.resolve("deepseek")
        saved = csw.load_json(csw.model_cache(path))
        with patch.object(csw, "fetch_models", side_effect=urllib.error.URLError("down")) as fetch:
            self.assertEqual(csw.models(path), saved["models"])
            fetch.assert_not_called()
            csw.write_json(csw.model_cache(path), {**saved, "fetched_at": 0})
            self.assertEqual(csw.models(path), saved["models"])
            fetch.assert_called_once()
            with self.assertRaises(OSError):  # asked for explicitly: say that it failed
                csw.models(path, refresh=True)
        with patch.object(csw, "fetch_models", return_value=[{"model": "deepseek-5", "label": "5"}]):
            self.assertIn("deepseek-5", self.csw("models", "deepseek")[1])
        self.assertEqual(csw.starting_model(path), "deepseek-5")  # the saved one is gone

    def test_orcarouter_puts_its_default_first_and_remembers_the_windows_it_omits(self):
        path = self.account("ORCAROUTER.main", {"env": {"ANTHROPIC_AUTH_TOKEN": "orca-key"}, "model": "orcarouter/auto"},
                            [("known", 262_144)])
        answer = {"data": [{"id": "big", "name": "Big one", "context_length": 1_048_576}, {"id": "known"}, {"id": "orcarouter/auto"}]}
        with patch.object(csw.urllib.request, "urlopen", return_value=io.BytesIO(json.dumps(answer).encode())) as request:
            rows = csw.models(path, refresh=True)
        self.assertEqual([(csw.model_id(row), row["label"], csw.window_label(row)) for row in rows],
                         [("orcarouter/auto", "orcarouter/auto", "sin verificar"), ("big[1m]", "Big one", "1M"), ("known", "known", "262K")])
        self.assertEqual((request.call_args.args[0].headers, request.call_args.args[0].unredirected_hdrs), ({}, {"Authorization": "Bearer orca-key"}))

    def test_cursor_receives_only_the_access_token_and_never_in_its_arguments(self):
        path = self.account("CURSOR.main", {"env": {"ANTHROPIC_BASE_URL": "http://127.0.0.1:18772"}, "model": "cursor:composer"})
        directory = csw.CONFIG_ROOT / "accounts/cursor-main/cursor"
        directory.mkdir(parents=True)
        csw.write_json(directory / "auth.json", {"accessToken": "cursor-access", "refreshToken": "never"})
        self.programs.return_value.stdout = "Models\n\ngpt-6-high - GPT 6 High\ncomposer - Composer\n"
        self.assertEqual([row["model"] for row in csw.models(path, refresh=True)], ["cursor:gpt-6-high", "cursor:composer"])
        self.assertEqual(self.programs.call_args.kwargs["env"]["CURSOR_AUTH_TOKEN"], "cursor-access")
        self.assertNotIn("cursor-access", str(self.programs.call_args.args))
        self.assertNotIn("never", str(self.programs.call_args))
        self.assertEqual(csw.normalize_model("cursor-ask:composer", path), "cursor-ask:composer")
        self.assertEqual(csw.normalize_model("gpt-6-high", path), "cursor:gpt-6-high")

    def test_models_get_the_mark_claude_code_reads_their_window_from(self):
        for model, expected in (("deepseek-flash", "deepseek-flash[1m]"), ("gpt-6[1m]", "gpt-6"), ("gpt-6-fast", "gpt-6-fast"),
                                ("opus", "opus"), ("claude-opus-5-5[1m]", "claude-opus-5-5[1m]")):
            self.assertEqual(csw.normalize_model(model), expected)
        with self.assertRaisesRegex(ValueError, "codex:main no ofrece deepseek-flash"):
            csw.normalize_model("deepseek-flash", csw.resolve("codex"))

    def test_choosing_the_model_an_account_starts_with(self):
        before = csw.LIVE.read_bytes()
        self.csw("model", "codex", "gpt-7")
        self.assertEqual(csw.read_json(csw.resolve("codex"))["model"], "gpt-7")
        self.csw("model", "claude:work", "fable")
        self.assertEqual(csw.LIVE.read_bytes(), before)
        self.csw("model", "claude:main", "fable")  # new sessions start there
        self.assertEqual(self.live["model"], "fable")
        for args in (("codex", "gpt-none"), ("codex",), ("claude:work", "gpt-7")):  # not offered, and nobody to ask
            with self.assertRaises(ValueError):
                self.csw("model", *args)
        self.assertEqual(csw.read_json(csw.resolve("codex"))["model"], "gpt-7")


class RouterTest(Accounts):
    def test_on_adds_the_other_accounts_to_the_session_and_off_takes_them_away(self):
        before = self.live
        self.csw("router", "on")
        self.assertEqual(self.live["env"], {"MY_VARIABLE": "kept", "ANTHROPIC_BASE_URL": csw.native_url(), "ANTHROPIC_API_KEY": "",
                                            "ANTHROPIC_AUTH_TOKEN": "", "CLAUDE_CODE_MAX_CONTEXT_TOKENS": "872000"})
        self.assertNotIn("deepseek-key", csw.LIVE.read_text())
        picker = self.live["modelPicker"]
        self.assertFalse(picker["replaceBuiltInOptions"])  # after Claude's own
        self.assertEqual([row["model"] for row in picker["options"]], ["gpt-7", "gpt-6", "deepseek-v4-pro[1m]", "deepseek-flash[1m]"])
        self.assertEqual(picker["options"][0], {"model": "gpt-7", "label": "Codex · GPT-7", "description": "gpt-7 · contexto 872K"})
        self.assertEqual(self.live["hooks"]["Stop"], [MINE])
        for event in ("SessionStart", "UserPromptSubmit", "StopFailure"):
            self.assertTrue(self.live["hooks"][event][0]["hooks"][0]["command"].endswith("csw hook"))
        self.assertEqual(self.services, [(action, csw.ROUTER_UNIT) for action in ("stop", "start", "enable")])
        written = csw.LIVE.read_bytes()
        self.csw("router", "on")
        self.assertEqual(csw.LIVE.read_bytes(), written)

        self.csw("deepseek")
        self.csw("router", "off")
        self.assertEqual(self.live, {**before, "model": "default", "env": {
            "MY_VARIABLE": "kept", "ANTHROPIC_BASE_URL": "", "ANTHROPIC_API_KEY": "", "ANTHROPIC_AUTH_TOKEN": ""}})
        self.assertEqual((csw.native_url(), self.services[-1]), ("", ("disable", "--now", csw.ROUTER_UNIT)))

    def test_nothing_changes_if_it_cannot_work(self):
        before = csw.LIVE.read_bytes()
        with patch.object(csw, "ensure_router", return_value=False), self.assertRaisesRegex(ValueError, "no se ha cambiado nada"):
            self.csw("router", "on")
        self.assertNotIn(("enable", csw.ROUTER_UNIT), self.services)  # nor does it start with the computer
        for path in (csw.ROOT / "settings.json.CLAUDE.main.bak", csw.ROOT / ".credentials.json"):
            path.unlink()
        with self.assertRaisesRegex(ValueError, "/login"):
            self.csw("router", "on")
        self.assertEqual((csw.LIVE.read_bytes(), csw.router_key()), (before, ""))

    def test_what_the_user_had_in_settings_is_not_lost(self):
        mine = {"env": {"ANTHROPIC_API_KEY": "my-key", "ANTHROPIC_BASE_URL": "http://127.0.0.1:4000", "CLAUDE_CODE_MAX_CONTEXT_TOKENS": "150000"},
                "modelPicker": {"options": [{"model": "mine", "label": "mine"}]}, "model": "opus"}
        csw.write_json(csw.LIVE, mine)
        self.csw("init")
        self.csw("model", "claude:main", "opus")
        self.assertEqual(self.live, mine)  # with the router off, everything there is the user's
        self.assertIn("antes-de-csw", self.csw("router", "on")[1])
        self.assertNotIn("my-key", csw.LIVE.read_text())
        copied = csw.ROOT / "settings.json.antes-de-csw"
        for change in ("on", "off", "on"):  # there is nothing of the user's in it any more
            self.assertNotIn("antes-de-csw", self.csw("router", change)[1])
            self.assertEqual(csw.load_json(copied), mine)

    def test_each_model_goes_to_its_account(self):
        self.assertEqual(csw.route_model("deepseek-flash[1m]"), {
            "url": "https://api.deepseek.com/anthropic", "token": "deepseek-key", "account": "deepseek:main"})
        self.assertEqual(csw.route_model("gpt-6-fast")["account"], "codex:main")
        for model in ("claude-opus-5-5", "unknown", "", None):
            self.assertIsNone(csw.route_model(model))
        path = csw.resolve("deepseek")
        csw.write_json(path, {"env": {"ANTHROPIC_BASE_URL": "http://127.0.0.1:18768/deepseek"}})  # the adapter of an older version
        self.assertEqual(csw.route_model("deepseek-flash")["url"], "https://api.deepseek.com/anthropic")
        csw.write_json(path, {"env": {"ANTHROPIC_AUTH_TOKEN": "deepseek-key"}, "model": "deepseek-v4-pro"})
        # A session that names its account never leaves it, not even for Claude Code's own small requests.
        self.assertEqual(csw.route_model("claude-haiku-4-5", "deepseek:main")["model"], "deepseek-v4-pro")
        self.assertNotIn("model", csw.route_model("deepseek-flash", "deepseek:main"))
        for account in ("claude:main", "codex:other"):
            self.assertIsNone(csw.route_model("gpt-6", account))

    def test_of_two_accounts_of_a_provider_the_last_chosen_serves_it(self):
        other = csw.read_json(csw.resolve("deepseek"))
        self.account("DEEPSEEK.zeta", {**other, "env": {**other["env"], "ANTHROPIC_AUTH_TOKEN": "zeta-key"}},
                     [("deepseek-v4-pro", 1_000_000), ("deepseek-new", None)])
        self.assertEqual(csw.route_model("deepseek-v4-pro")["account"], "deepseek:main")
        self.assertEqual(csw.route_model("deepseek-new")["account"], "deepseek:zeta")  # only that one has it
        self.csw("zeta")
        self.assertEqual(csw.route_model("deepseek-v4-pro")["token"], "zeta-key")
        self.csw("codex")
        self.assertIn("Los modelos de DeepSeek van con deepseek:zeta", self.csw("list")[1])
        self.assertEqual([row["model"] for row in csw.picker_options()].count("deepseek-v4-pro[1m]"), 1)
        # csw run keeps its session on the account it names, and leaves the others where they were.
        args, _ = self.opened("run", "deepseek:main", "--chrome")
        self.assertEqual(json.loads(args[1]), {"env": {"ANTHROPIC_CUSTOM_HEADERS": "X-Csw-Account: deepseek:main"}})
        self.assertEqual(args[2:], ["--model", "deepseek-v4-pro[1m]", "--chrome"])
        self.assertEqual(csw.route_model("deepseek-v4-pro", None, "deepseek:main")["account"], "deepseek:main")
        self.assertEqual(csw.route_model("gpt-6", None, "deepseek:main")["account"], "codex:main")  # /model still reaches all
        self.assertIsNone(csw.route_model("claude-opus-5-5", None, "deepseek:main"))
        self.csw("deepseek:main")
        self.assertEqual(csw.route_model("deepseek-v4-pro")["account"], "deepseek:main")

    def test_a_list_of_hundreds_adds_only_its_default_model(self):
        self.account("ORCAROUTER.main", {"env": {}, "model": "m7"}, [(f"m{number}", None) for number in range(200)])
        self.assertEqual([row["model"] for row in csw.picker_options() if "Orca" in row["label"]], ["m7"])
        self.assertEqual(csw.find_model("m150")[1]["model"], "m150")  # written by hand, any other works too

    def test_new_models_reach_the_sessions_by_themselves(self):
        self.csw("router", "on")

        def fetch(path):
            if csw.provider(path) == "Codex":
                return [{"model": "gpt-8", "label": "8"}]
            raise OSError("down")
        with patch.object(csw, "fetch_models", side_effect=fetch):
            csw.renew_models()
        self.assertEqual([row["model"] for row in self.live["modelPicker"]["options"]], ["gpt-8", "deepseek-v4-pro[1m]", "deepseek-flash[1m]"])

    def test_the_hook_starts_a_stopped_router_and_blocks_only_if_it_cannot(self):
        self.assertEqual(self.csw("hook", stdin="{}"), (0, ""))  # router off: nothing to do
        self.csw("router", "on")
        self.services.clear()
        for name in ("hook", "shared-hook", "inherit-hook"):  # sessions opened before the update use the old names
            self.assertEqual(self.csw(name, stdin="{}"), (0, ""))
        self.assertEqual(self.services, [])
        self.router_up = False
        self.assertEqual(self.csw("hook", stdin="{}"), (0, ""))
        self.assertEqual(self.services, [("start", csw.ROUTER_UNIT)])
        with patch.object(csw, "answers", return_value=False), patch.object(csw.time, "time", side_effect=range(0, 1000, 5)):
            status, text = self.csw("hook", stdin="{}")
        self.assertEqual(status, 2)
        self.assertIn("csw router off", text)

    def test_restart_and_status(self):
        with self.assertRaisesRegex(ValueError, "csw router on"):
            self.csw("router", "restart")
        self.assertIn("apagado", self.csw("router")[1])
        self.csw("router", "on")
        self.assertIn("activo", self.csw("router", "status")[1])
        self.assertIn("reiniciado", self.csw("router", "restart")[1])
        self.assertEqual(self.services[-2:], [("stop", csw.ROUTER_UNIT), ("start", csw.ROUTER_UNIT)])
        with patch.object(csw, "systemctl"), self.assertRaisesRegex(ValueError, "no puede parar"):  # it goes on running
            self.csw("router", "restart")
        self.router_up = False
        self.assertIn("csw router restart", self.csw("router")[1])


class UpgradeTest(Accounts):
    def old_settings(self, **env):
        old = '"C:/Python311/python.exe" C:/Users/x/.local/bin/csw '
        csw.write_json(csw.LIVE, {
            "env": {"MY_VARIABLE": "kept", "CSW_PROFILE": "codex:main", "CSW_PROVIDER": "Codex", "ANTHROPIC_AUTH_TOKEN": "unused",
                    "ANTHROPIC_BASE_URL": "http://127.0.0.1:18771", "CLAUDE_CODE_SUBAGENT_MODEL": "inherit", "ENABLE_TOOL_SEARCH": "false", **env},
            "model": "gpt-6", "apiKeyHelper": "", "modelPicker": {"replaceBuiltInOptions": True, "options": []},
            "hooks": {"PreToolUse": [MINE, {"matcher": "^(Agent|Workflow)$", "hooks": [{"type": "command", "command": old + "inherit-hook"}]}],
                      "Stop": [{"hooks": [*MINE["hooks"], {"type": "command", "command": old + "shared-hook"}]}],
                      "SessionEnd": [{"hooks": [{"type": "command", "command": "/usr/bin/python3 /home/x/.local/bin/csw shared-hook"}]}]}})

    def test_settings_of_older_versions_become_native_ones(self):
        self.old_settings()
        self.csw("init")
        self.assertEqual(set(self.live["env"]), {"MY_VARIABLE", "ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",
                                                 "CLAUDE_CODE_MAX_CONTEXT_TOKENS"})
        self.assertEqual((self.live["env"]["ANTHROPIC_BASE_URL"], self.live["env"]["ANTHROPIC_AUTH_TOKEN"]), (csw.native_url(), ""))
        self.assertEqual(self.live["model"], "gpt-6")  # what the user had chosen
        self.assertNotIn("apiKeyHelper", self.live)
        hooks = self.live["hooks"]
        self.assertEqual((hooks["PreToolUse"], hooks["Stop"], hooks.get("SessionEnd")), ([MINE], [MINE], None))
        self.assertNotRegex(json.dumps(hooks), "shared-hook|inherit-hook")

    def test_updating_restarts_the_router_but_respects_one_turned_off(self):
        self.csw("router", "on")
        self.services.clear()
        self.csw("init")
        self.assertEqual(self.services, [("stop", "claude-code-proxy@codex-main.service"), ("stop", csw.ROUTER_UNIT), ("start", csw.ROUTER_UNIT)])
        self.csw("router", "off")
        self.csw("init")
        self.assertEqual(csw.router_key(), "")

    def test_the_first_run_registers_the_login_claude_code_has(self):
        for path in csw.profiles():
            path.unlink()
        csw.write_json(csw.ROOT / ".claude.json", {"oauthAccount": {"emailAddress": "Ana.Lopez@example.invalid"}})
        self.assertIn("claude:ana-lopez", self.csw("init")[1])
        path = csw.ROOT / "settings.json.CLAUDE.ana-lopez.bak"
        self.assertEqual((csw.claude_login(), csw.read_json(path)), (path, {"env": {}, "model": "opus"}))
        self.assertEqual(csw.router_key(), "")  # Claude alone needs no router
        before = path.read_bytes()
        self.csw("init")
        self.assertEqual((path.read_bytes(), csw.profiles()), (before, [path]))

    def test_a_damaged_account_is_named(self):
        csw.atomic_write(csw.resolve("work"), "{damaged")
        with self.assertRaisesRegex(ValueError, "settings.json.CLAUDE.work.bak"):
            self.csw("list")

    def test_without_a_login_the_first_run_only_explains(self):
        for path in [*csw.profiles(), csw.ROOT / ".credentials.json"]:
            path.unlink()
        self.assertIn("/login", self.csw("init")[1])
        self.assertEqual(csw.profiles(), [])

    def test_a_damaged_settings_file_is_never_overwritten(self):
        csw.atomic_write(csw.LIVE, "{damaged")
        for args in (["router", "on"], ["claude:work"], ["model", "codex", "gpt-7"]):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.csw(*args)
        self.assertEqual((csw.LIVE.read_text(), self.login()), ("{damaged", "main-refresh"))

    @unittest.skipIf(os.name == "nt", "Windows relies on the permissions of the user's folder")
    def test_files_with_secrets_are_private(self):
        self.csw("router", "on")
        for path in (csw.LIVE, csw.ROOT / "router.key", csw.resolve("deepseek")):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)


class ClaudeLoginTest(Accounts):
    def test_switching_swaps_the_login_claude_code_itself_uses(self):
        csw.write_json(csw.ROOT / ".credentials.json", {"mcpOAuth": {"keep": 1}, "claudeAiOauth": {"refreshToken": "main-refresh"}})
        csw.write_json(csw.ROOT / ".claude.json", {"userID": "keep", "oauthAccount": {"emailAddress": "main@example.invalid"}})
        self.csw("work")
        self.assertEqual(csw.load_json(csw.ROOT / ".credentials.json"),
                         {"mcpOAuth": {"keep": 1}, "claudeAiOauth": {"accessToken": "work", "refreshToken": "work-refresh"}})
        self.assertEqual(csw.load_json(csw.ROOT / ".claude.json"), {"userID": "keep", "oauthAccount": {"emailAddress": "work@example.invalid"}})
        self.assertEqual((csw.claude_login(), self.live["model"]), (csw.resolve("work"), "sonnet"))
        self.assertEqual(csw.load_json(csw.ROOT / "accounts/claude/main/.claude.json"), {"oauthAccount": {"emailAddress": "main@example.invalid"}})
        # Claude Code renews the login while it is in use: that one is kept for the next time.
        self.credentials(csw.ROOT, "renewed")
        self.csw("1")
        self.assertEqual((self.login(), self.login(csw.ROOT / "accounts/claude/work")), ("main-refresh", "renewed-refresh"))
        self.assertEqual(self.live["model"], "opus")

    def test_an_account_without_login_or_with_an_open_session_changes_nothing(self):
        before = csw.LIVE.read_bytes()
        with csw.account_lock(csw.resolve("work")), self.assertRaisesRegex(ValueError, "sesión abierta"):
            self.csw("work")
        (csw.ROOT / "accounts/claude/work/.credentials.json").unlink()
        with self.assertRaisesRegex(ValueError, "csw login claude:work"):
            self.csw("work")
        self.assertEqual((csw.LIVE.read_bytes(), self.login()), (before, "main-refresh"))

    def test_a_login_that_cannot_be_read_now_is_not_replaced(self):
        (csw.ROOT / ".credentials.json").write_text('{"claudeAiOauth": {"refr')  # Claude Code is writing it
        with self.assertRaisesRegex(ValueError, "a medio escribir"):
            self.csw("work")
        self.credentials(csw.ROOT, "main")
        self.csw("work")
        self.assertEqual((self.login(), self.login(csw.ROOT / "accounts/claude/main")), ("work-refresh", "main-refresh"))

    def test_a_switch_cut_short_can_be_repeated(self):
        write = csw.atomic_write

        def cut(path, text):
            if path.name == ".claude-login":
                raise KeyboardInterrupt
            write(path, text)
        with patch.object(csw, "atomic_write", cut), self.assertRaises(KeyboardInterrupt):
            self.csw("work")
        self.assertEqual((csw.claude_login(), self.login()), (csw.resolve("claude:main"), "work-refresh"))
        self.csw("work")
        self.assertEqual((csw.claude_login(), self.login()), (csw.resolve("work"), "work-refresh"))
        self.assertEqual(self.login(csw.ROOT / "accounts/claude/main"), "main-refresh")

    def test_a_login_made_without_csw_gets_an_account_before_another_takes_its_place(self):
        for path in (csw.ROOT / "settings.json.CLAUDE.main.bak", csw.ROOT / ".claude-login"):
            path.unlink()
        with patch.object(csw.subprocess, "call", side_effect=lambda command, env: self.credentials(Path(env["CLAUDE_CONFIG_DIR"]), "new")):
            self.csw("add", "claude", "new")
        self.assertEqual((csw.claude_login(), self.login()), (csw.resolve("claude:main"), "main-refresh"))
        (csw.ROOT / ".claude-login").unlink()  # its name is taken, perhaps by another login
        self.assertIn("claude:main2", self.csw("list")[1])
        self.assertEqual(csw.claude_login(), csw.resolve("claude:main2"))

    def test_a_model_that_is_gone_is_never_taken_for_one_of_claude(self):
        self.csw("codex")
        csw.write_json(csw.model_cache(csw.resolve("codex")), {"models": [{"model": "gpt-9", "label": "9"}]})
        self.assertEqual(self.opened("run", "claude:main")[0], ["--model", "opus"])
        self.csw("claude:main")
        self.assertEqual((self.live["model"], csw.starting_model(csw.resolve("claude:main"))), ("opus", "opus"))
        csw.write_json(csw.resolve("work"), {"env": {}, "model": "gpt-6"})  # saved so by an older version
        self.assertEqual(csw.starting_model(csw.resolve("work")), "default")

    def test_going_through_another_provider_keeps_the_claude_model(self):
        csw.write_json(csw.LIVE, {**self.live, "model": "fable"})  # chosen with /model
        self.csw("codex")
        self.assertEqual((self.live["model"], csw.claude_login()), ("gpt-6", csw.resolve("claude:main")))
        self.csw("deepseek")
        self.csw("claude:main")
        self.assertEqual(self.live["model"], "fable")

    def test_a_second_account_has_its_own_login_and_shares_the_rest(self):
        (csw.ROOT / "skills").mkdir()
        csw.write_json(csw.ROOT / ".claude.json", {"mcpServers": {"mine": {"command": "x"}}, "oauthAccount": {"emailAddress": "main"}})
        with patch.object(csw.subprocess, "call", return_value=0) as call:
            self.csw("add", "claude", "new")
        self.assertEqual(call.call_args.args[0][1:], ["--setting-sources", "", "auth", "login", "--claudeai"])
        environment = call.call_args.kwargs["env"]
        directory = Path(environment["CLAUDE_CONFIG_DIR"])
        self.assertEqual(directory, csw.ROOT / "accounts/claude/new")
        self.assertNotIn("ANTHROPIC_API_KEY", environment)
        self.assertEqual((directory / "skills").resolve(), (csw.ROOT / "skills").resolve())
        self.assertFalse((directory / ".credentials.json").exists())
        self.assertEqual(csw.load_json(directory / ".claude.json"), {"mcpServers": {"mine": {"command": "x"}}})
        self.assertEqual(csw.claude_login(), csw.resolve("claude:main"))
        self.csw("work")  # and so does the one that was in use
        directory = Path(self.opened("run", "claude:main")[1]["CLAUDE_CONFIG_DIR"])
        self.assertEqual(csw.load_json(directory / ".claude.json"), {"oauthAccount": {"emailAddress": "main"}, "mcpServers": {"mine": {"command": "x"}}})

    def test_renewing_the_login_in_use_renews_the_one_claude_code_reads(self):
        with patch.object(csw.subprocess, "call", return_value=0) as call:
            self.csw("login", "claude:main")
        self.assertEqual(call.call_args.kwargs["env"]["CLAUDE_CONFIG_DIR"], str(csw.ROOT))

    def test_the_first_claude_account_is_the_one_in_use(self):
        for path in [*csw.profiles(), csw.ROOT / ".claude-login", csw.ROOT / ".credentials.json"]:
            path.unlink()

        def browser_login(command, env):
            self.credentials(Path(env["CLAUDE_CONFIG_DIR"]), "first")
            return 0
        with patch.object(csw.subprocess, "call", side_effect=browser_login):
            self.csw("add", "claude", "first")
        self.assertEqual((csw.claude_login(), self.login()), (csw.resolve("first"), "first-refresh"))

    def test_renaming_takes_the_login_along(self):
        self.csw("rename", "claude:main", "one")
        self.csw("rename", "work", "two")
        self.assertEqual(csw.claude_login(), csw.resolve("claude:one"))
        self.csw("two")
        self.csw("claude:one")
        self.assertEqual((self.login(), self.login(csw.ROOT / "accounts/claude/two")), ("main-refresh", "work-refresh"))
        self.csw("rename", "deepseek", "ds")
        self.assertEqual(len(csw.offered(csw.resolve("ds"))), 2)
        for account, name in (("two", "one"), ("codex", "x"), ("two", "Bad Name")):
            with self.subTest(account=account, name=name), self.assertRaises(ValueError):
                self.csw("rename", account, name)

    def test_a_rename_that_fails_halfway_is_undone(self):
        replace = Path.replace
        for busy in ("accounts/claude/work", "settings.json.CLAUDE.work.bak"):

            def fail(path, target):
                if path == csw.ROOT / busy:
                    raise PermissionError("open in another program")
                return replace(path, target)
            with self.subTest(busy=busy), patch.object(Path, "replace", fail), self.assertRaises(OSError):
                self.csw("rename", "work", "job")
            self.csw("work")
            self.assertEqual(self.login(), "work-refresh")
            self.csw("claude:main")


class OtherAccountsTest(Accounts):
    def test_an_api_key_is_asked_once_stored_apart_and_turns_the_router_on(self):
        answer = io.BytesIO(b'{"data": [{"id": "glm-5.3-flash"}, {"id": "glm-5.3"}, {"id": "embedding"}]}')
        with patch.object(csw.getpass, "getpass", return_value=" glm-key "), patch.object(csw.urllib.request, "urlopen", return_value=answer):
            self.csw("add", "glm", "home")
        self.assertEqual(csw.read_json(csw.resolve("glm")), {
            "env": {"ANTHROPIC_BASE_URL": "https://api.z.ai/api/anthropic", "ANTHROPIC_AUTH_TOKEN": "glm-key"}, "model": "glm-5.3"})
        self.assertIn("glm-5.3-flash[1m]", [row["model"] for row in self.live["modelPicker"]["options"]])
        self.assertNotIn("glm-key", csw.LIVE.read_text())
        with patch.object(csw.getpass, "getpass", return_value="wrong"):  # the provider rejects it
            self.assertIn("comprueba que sea la correcta", self.csw("add", "deepseek", "second")[1])
        with patch.object(csw.getpass, "getpass", return_value=""), self.assertRaisesRegex(ValueError, "vacía"):
            self.csw("add", "deepseek", "third")
        with self.assertRaisesRegex(ValueError, "csw login"):
            self.csw("add", "deepseek", "main")
        self.assertEqual([csw.profile_label(path) for path in csw.other_accounts()], ["codex:main", "deepseek:main", "deepseek:second", "glm:home"])

    def test_each_codex_account_has_its_own_proxy_and_login(self):
        with patch.object(csw.subprocess, "call", return_value=0) as call, patch.dict(os.environ, {"CURSOR_AUTH_TOKEN": "of-this-shell"}):
            self.csw("add", "codex", "one")
            self.assertEqual(call.call_args.args[0], ["claude-code-proxy", "codex", "auth", "device"])  # a short code, no browser
            self.assertEqual(call.call_args.kwargs["env"]["CCP_CONFIG_DIR"], str(csw.CONFIG_ROOT / "accounts/codex-one"))
            self.assertNotIn("CURSOR_AUTH_TOKEN", call.call_args.kwargs["env"])
            self.csw("add", "codex", "two", "--browser")
            self.assertEqual(call.call_args.args[0][-1], "login")
        self.assertIn(("enable", "--now", "claude-code-proxy@codex-one.service"), self.services)
        urls = {csw.read_json(csw.resolve(name))["env"]["ANTHROPIC_BASE_URL"] for name in ("codex:one", "codex:two", "codex:main")}
        self.assertEqual(len(urls), 3)
        self.assertNotIn(f"http://127.0.0.1:{csw.ROUTER_PORT}", urls)
        self.csw("remove", "codex:one")
        with patch.object(csw.subprocess, "call", return_value=0):
            self.csw("add", "codex", "three")  # not on the port of one, which may come back
        self.assertNotIn(csw.read_json(csw.resolve("codex:three"))["env"]["ANTHROPIC_BASE_URL"], urls)

    def test_a_stopped_proxy_is_started_and_a_missing_login_explained(self):
        with patch.object(csw, "answers", side_effect=[False, False, True]):
            csw.check_proxy(csw.resolve("codex"))
        self.assertEqual(self.services, [("start", "claude-code-proxy@codex-main.service")])
        with patch.object(csw, "authenticated", return_value=False):
            self.assertFalse(csw.revive_account("codex:main"))
            with self.assertRaisesRegex(ValueError, "csw login codex:main"):
                self.csw("run", "codex")
        self.assertTrue(csw.revive_account("codex:main"))

    def test_doctor_says_what_each_account_is_missing(self):
        self.assertEqual(self.csw("doctor")[0], 0)
        (csw.ROOT / "accounts/claude/work/.credentials.json").unlink()
        csw.write_json(csw.resolve("deepseek"), {"env": {}, "model": "x"})
        with patch.object(csw, "authenticated", return_value=False):
            status, text = self.csw("doctor")
        self.assertEqual(status, 1)
        self.assertEqual([line.split()[1] for line in text.splitlines() if line.startswith("!!")], ["claude:work", "codex:main", "deepseek:main"])
        for fix in ("csw login claude:work", "csw login codex:main", "csw remove deepseek:main"):
            self.assertIn(fix, text)


class RemovalTest(Accounts):
    def archive(self):
        return next((csw.ROOT / "removed-accounts").iterdir())

    def test_a_removed_account_comes_back_whole(self):
        for name in ("codex:main", "deepseek:main", "claude:work"):
            with self.subTest(name=name):
                path, (directory, _) = csw.resolve(name), csw.account_directory(csw.resolve(name))
                if directory:
                    directory.mkdir(parents=True, exist_ok=True)
                    (directory / "secret").write_text("login")
                before, models = path.read_bytes(), csw.offered(path)
                self.csw("remove", name)
                self.assertFalse(path.exists() or (directory and directory.exists()))
                self.csw("restore", self.archive().name)
                self.assertEqual((path.read_bytes(), csw.offered(path)), (before, models))
                self.assertTrue(not directory or (directory / "secret").is_file())
                shutil.rmtree(self.archive())
        self.assertEqual(self.services, [("disable", "--now", "claude-code-proxy@codex-main.service"),
                                         ("enable", "--now", "claude-code-proxy@codex-main.service")])

    def test_removing_the_account_new_sessions_start_with_goes_back_to_claude(self):
        self.csw("deepseek")
        self.csw("remove", "deepseek")
        self.assertEqual(self.live["model"], "opus")
        self.assertNotIn("deepseek", json.dumps(self.live["modelPicker"]))

    def test_an_account_in_use_stays(self):
        with self.assertRaisesRegex(ValueError, "en uso"):
            self.csw("remove", "claude:main")

        def while_open(*_):
            with self.assertRaisesRegex(ValueError, "sesión abierta con codex:main"):
                self.csw("remove", "codex")
            return 0
        with patch.object(csw, "run_child", side_effect=while_open) as child:
            self.csw("run", "codex")
        child.assert_called_once()
        self.assertEqual(len(csw.profiles()), 4)

    def test_a_removal_that_fails_halfway_is_undone(self):
        path = csw.resolve("codex")
        directory = csw.account_directory(path)[0]
        directory.mkdir(parents=True)
        before, replace = (path.read_bytes(), csw.offered(path)), Path.replace

        def fail(source, target):
            if source == path:
                raise OSError("in use")
            return replace(source, target)
        with patch.object(Path, "replace", fail), self.assertRaises(OSError):
            self.csw("remove", "codex")
        self.assertEqual((path.read_bytes(), csw.offered(path), directory.is_dir()), (*before, True))
        self.assertEqual(self.services[-1], ("enable", "--now", "claude-code-proxy@codex-main.service"))

    def test_restoring_never_overwrites_nor_leaves_its_folder(self):
        self.csw("remove", "deepseek")
        self.account("DEEPSEEK.main", {"env": {}, "model": "x"})
        for identifier in (self.archive().name, "../outside", "..", "/tmp/something", "nothing"):
            with self.subTest(identifier=identifier), self.assertRaises(ValueError):
                self.csw("restore", identifier)
        csw.write_json(self.archive() / "metadata.json", {"profile": "../settings.json"})
        with self.assertRaises(ValueError):
            self.csw("restore", self.archive().name)


class RunTest(Accounts):
    def test_another_provider_runs_on_the_claude_login_with_its_model(self):
        args, environment = self.opened("run", "codex", "--dangerously-skip-permissions", "--chrome")
        self.assertEqual(args, ["--model", "gpt-6", "--dangerously-skip-permissions", "--chrome"])
        self.assertEqual(environment["ANTHROPIC_BASE_URL"], csw.native_url())  # it turned the router on
        self.assertEqual(environment["CLAUDE_CONFIG_DIR"], str(csw.ROOT))
        self.assertNotIn("ANTHROPIC_API_KEY", environment)
        self.assertEqual(self.live["model"], "opus")  # the other sessions are left alone
        self.assertEqual(self.opened("run", "deepseek", "--", "--model=deepseek-flash", "hi")[0], ["--model=deepseek-flash[1m]", "hi"])
        with self.assertRaisesRegex(ValueError, "no ofrece gpt-6"):
            self.csw("run", "deepseek", "--model", "gpt-6")

    def test_nothing_with_a_key_is_left_behind(self):
        before = {path for path in csw.ROOT.rglob("*")}
        self.csw("router", "on")
        for args in (["codex"], ["deepseek", "--", "--bare", "-p", "hi"], ["claude:main"]):
            args, environment = self.opened("run", *args)
            self.assertNotIn("deepseek-key", json.dumps([args, environment]))
            self.assertNotIn(csw.router_key(), json.dumps(args))  # other users of a Linux machine can read arguments
        new = {path.name for path in set(csw.ROOT.rglob("*")) - before if path.is_file()}
        self.assertEqual({name for name in new if not name.endswith(".lock")}, {"router.key"})

    def test_what_csw_says_never_mixes_with_the_answer_of_claude(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()), patch.object(csw, "run_child", return_value=0):
            csw.main(["run", "deepseek", "--", "--bare", "-p", "hi"])  # it turns the router on
        self.assertEqual((output.getvalue(), bool(csw.router_key())), ("", True))

    def test_a_bare_session_names_the_account_that_pays(self):
        args, environment = self.opened("run", "deepseek:main", "--", "--bare", "-p", "--safe-mode", "--model", "deepseek-flash[1m]")
        self.assertEqual(json.loads(args[1]), {"env": {"ANTHROPIC_AUTH_TOKEN": "csw/deepseek:main"}})
        self.assertEqual(args[2:], ["--bare", "-p", "--safe-mode", "--model", "deepseek-flash[1m]"])
        self.assertEqual((environment["ANTHROPIC_BASE_URL"], environment["CLAUDE_CODE_MAX_CONTEXT_TOKENS"]), (csw.native_url(), "872000"))
        mine = csw.ROOT / "mine.json"
        csw.write_json(mine, {"theme": "light", "env": {"MINE": "1"}})
        for option in (["--settings", str(mine)], [f"--settings={mine.read_text()}"]):
            args, _ = self.opened("run", "codex", "--bare", *option, "-p", "hi")
            self.assertEqual(json.loads(args[1]), {"theme": "light", "env": {"MINE": "1", "ANTHROPIC_AUTH_TOKEN": "csw/codex:main"}})
            self.assertEqual(args[2:], ["--model", "gpt-6", "--bare", "-p", "hi"])

    def test_a_claude_account_starts_on_claude_whatever_the_others_start_on(self):
        self.assertEqual(self.opened("run", "claude:main", "--chrome")[0], ["--chrome"])
        self.csw("codex")
        self.assertEqual(self.opened("run", "claude:main", "--chrome")[0], ["--model", "opus", "--chrome"])
        self.assertEqual(self.opened("run", "claude:main", "--resume", "x")[0], ["--resume", "x"])  # it keeps its own model
        self.assertEqual(self.opened("run")[0], [])
        self.assertEqual(self.opened("run", "--", "fix this")[0], ["fix this"])

    def test_a_claude_account_not_in_use_runs_apart_with_the_same_settings(self):
        self.csw("router", "on")
        _, environment = self.opened("run", "work")
        directory = Path(environment["CLAUDE_CONFIG_DIR"])
        self.assertEqual(directory, csw.ROOT / "accounts/claude/work")
        self.assertEqual(csw.read_json(directory / "settings.json"), {**self.live, "model": "sonnet"})
        self.assertEqual((self.login(), self.login(directory)), ("main-refresh", "work-refresh"))

    def test_without_the_router_claude_talks_to_anthropic(self):
        self.assertNotIn("ANTHROPIC_BASE_URL", self.opened("run", "claude:main")[1])
        self.assertEqual(csw.router_key(), "")

    def test_claude_subcommands_need_no_model_router_or_proxy(self):
        with patch.object(csw, "check_proxy", side_effect=AssertionError), patch.object(csw, "ensure_router", side_effect=AssertionError):
            self.assertEqual(self.opened("run", "codex", "--", "mcp", "list")[0], ["mcp", "list"])

    def test_the_wrapper_of_older_versions_still_opens_claude(self):
        self.assertEqual(self.opened("launch", "--", "--chrome")[0], ["--chrome"])

    def test_the_exit_status_and_output_of_claude_are_passed_on(self):
        with tempfile.TemporaryFile() as output:
            self.assertEqual(csw.run_child([sys.executable, "-c", "print('hi'); raise SystemExit(3)"], dict(os.environ), output), 3)
            output.seek(0)
            self.assertEqual(output.read().strip(), b"hi")


class DelegateTest(Accounts):
    def delegate(self, *args, answer=None, status=0, stdin=""):
        def run(command, environment, stdout):
            stdout.write(json.dumps(answer).encode() if answer else b"")
            self.command = command
            return status
        with patch.object(csw, "run_child", side_effect=run):
            return self.csw("delegate", *args, stdin=stdin)

    def test_an_executor_only_edits_files_and_knows_nothing_else(self):
        status, text = self.delegate("deepseek", "--model", "deepseek-flash", "change", "this", answer={
            "result": "Hecho.\nOK: calc.py", "num_turns": 2, "modelUsage": {"deepseek-flash": {"inputTokens": 7, "outputTokens": 5}}})
        self.assertEqual(status, 0)
        self.assertIn("[deepseek-flash · 2 turnos · 7 tokens leídos, 0 de caché, 5 escritos]", text)
        option = lambda name: self.command[self.command.index(name) + 1]
        self.assertIn("--bare", self.command)
        self.assertEqual((option("-p"), option("--model")), ("change this", "deepseek-flash[1m]"))
        self.assertEqual((option("--tools"), option("--permission-mode")), ("Read,Edit,Write,Grep,Glob", "acceptEdits"))

    def test_a_subscription_reads_the_task_from_standard_input_without_bare(self):
        self.delegate("claude:main", stdin="a long task\n", answer={"result": "OK: x"})
        self.assertNotIn("--bare", self.command)
        self.assertEqual(self.command[self.command.index("-p") + 1], "a long task\n")
        for args in ((), ("claude:main",)):
            with self.assertRaises(ValueError):
                self.delegate(*args, stdin="  ")

    def test_the_exit_status_tells_the_orchestrator_what_happened(self):
        for expected, answer in ((0, {"result": "OK: x"}), (1, {"result": "FAIL: falta el tipo"}), (1, None),
                                 (1, {"result": "OK: x", "permission_denials": [{"tool_name": "Edit"}]}),
                                 (3, {"result": "You've hit your weekly limit · resets 4pm", "is_error": True})):
            with self.subTest(answer=answer):
                self.assertEqual(self.delegate("deepseek", "x", answer=answer)[0], expected)


class OrchestrateTest(Accounts):
    def setUp(self):
        super().setUp()
        self.home = csw.ROOT / "home"
        self.home.mkdir()
        (csw.ROOT / "skills/orquestar").mkdir(parents=True)
        self.enterContext(patch.object(csw.Path, "home", return_value=self.home))
        self.enterContext(patch.object(csw.shutil, "which", return_value="codex"))
        self.child = self.enterContext(patch.object(csw, "run_child", return_value=0))
        self.programs.return_value.stdout = "codex-cli 0.177.4\n"

    def orchestrate(self, *args, answer):
        with patch("builtins.input", return_value=answer):
            self.csw("orchestrate", *args)
        return self.child.call_args.args[0] if self.child.called else None

    def test_codex_directs_in_persistent_mode_with_the_accounts_its_owner_names(self):
        self.assertIsNone(self.orchestrate("una web", answer=""))  # nobody authorized: nothing starts
        command = self.orchestrate("una", "web", answer="4")
        self.assertTrue(command[-1].startswith("$orquestar una web Autorizo expresamente"))
        self.assertIn("a ninguna otra: deepseek:main (DeepSeek, modelo deepseek-v4-pro[1m]).", command[-1])
        for option in ("model_reasoning_effort=persistent", "daybreak=false", "--approve-for-me"):
            self.assertIn(option, command)
        self.assertNotIn("bypass", " ".join(command))
        self.assertTrue((self.home / ".agents/skills/orquestar").is_dir())
        self.assertEqual(self.orchestrate("--continue", answer="t")[1:3], ["resume", "--last"])
        with self.assertRaisesRegex(ValueError, "Número de cuenta"):
            self.orchestrate("x", answer="9")

    def test_it_does_not_start_where_it_would_do_harm_or_pretend(self):
        with patch.object(csw.Path, "cwd", return_value=self.home), self.assertRaisesRegex(ValueError, "carpeta del proyecto"):
            self.orchestrate("x", answer="t")
        self.programs.return_value.stdout = "codex-cli 0.172.0\n"  # it would work at medium effort without saying so
        with self.assertRaisesRegex(ValueError, "codex update"):
            self.orchestrate("x", answer="t")
        with patch.object(csw.shutil, "which", return_value=None), self.assertRaisesRegex(ValueError, "Codex CLI"):
            self.orchestrate("x", answer="t")
        self.child.assert_not_called()


class StatusLineTest(Accounts):
    def test_it_names_the_account_that_answers(self):
        line = lambda model, **extra: self.csw("statusline", stdin=json.dumps({"model": {"id": model}, **extra}))[1].strip()
        self.assertEqual(line("deepseek-flash[1m]", context_window={"context_window_size": 1_000_000}), "deepseek:main · deepseek-flash · 1M")
        self.assertEqual(line("claude-opus-5-5"), "claude · claude-opus-5-5")

    def test_accents_survive_the_pipes(self):
        environment = {k: v for k, v in os.environ.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}  # nobody's help
        with subprocess.Popen([sys.executable, CSW_PATH, "statusline"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              env={**environment, "CSW_CONFIG_DIR": str(csw.ROOT)}) as process:
            self.assertEqual(process.communicate('{"model": {"id": "señal"}}'.encode())[0].decode().strip(), "claude · señal")


class InstallerTest(unittest.TestCase):
    def test_windows_powershell_can_read_it(self):
        self.assertTrue((Path(__file__).parent.parent / "install.ps1").read_bytes().isascii())  # it takes a script without a BOM for ANSI


@unittest.skipUnless(os.name == "nt", "Windows has no systemd: csw keeps the services itself")
class WindowsServiceTest(unittest.TestCase):
    UNIT, KEY = "csw-router.service", rf"Software\csw-test-run-{os.getpid()}"

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="csw-svc-", ignore_cleanup_errors=True)
        self.addCleanup(self.remove, temporary)
        self.root = Path(temporary.name)
        shutil.copy(Path(CSW_PATH).parent / "modules/portable.py", self.root)
        (self.root / "router.py").write_text("import time; time.sleep(60)")  # not the real one
        spec = importlib.util.spec_from_file_location("portable_copy", self.root / "portable.py")
        self.portable = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.portable)
        self.portable.RUN_KEY = self.KEY  # never this machine's real logon entries
        self.addCleanup(self.delete_key)
        self.addCleanup(self.service, "stop")

    def remove(self, temporary):
        deadline = time.time() + 5  # Windows lets go of the log a moment after the process ends
        while self.root.exists() and time.time() < deadline:
            temporary.cleanup()
            time.sleep(0.05)

    def delete_key(self):
        import winreg
        with contextlib.suppress(FileNotFoundError):
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, self.KEY)

    def service(self, *args):
        self.portable.systemctl([*args, self.UNIT], self.root, self.root / "proxy")
        return self.portable._alive(self.root / "services" / (self.UNIT + ".pid"))

    def test_start_runs_one_process_and_stop_ends_it(self):
        pid = self.service("start")
        self.assertTrue(pid)
        self.assertEqual(self.service("start"), pid)
        self.assertIsNone(self.service("stop"))
        self.assertIsNone(self.portable.process_start(pid))
        with self.assertRaisesRegex(ValueError, "desconocido"):
            self.portable.systemctl(["start", "other.service"], self.root, self.root)

    def test_of_several_starts_at_once_only_one_counts(self):
        with concurrent.futures.ThreadPoolExecutor(12) as pool:
            self.assertEqual(len(set(pool.map(lambda _: self.service("start"), range(12)))), 1)

    def test_a_stop_that_windows_refuses_is_told(self):
        pid = self.service("start")
        with patch.object(self.portable.subprocess, "run", return_value=subprocess.CompletedProcess([], 1)), self.assertRaisesRegex(OSError, str(pid)):
            self.service("stop")
        self.assertEqual(self.service("start"), pid)  # it is still the one that counts

    def test_enable_starts_it_at_logon_without_a_window(self):
        import winreg
        self.assertIsNone(self.service("enable"))
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.KEY) as key:
            command = winreg.QueryValueEx(key, "csw " + self.UNIT)[0]
        self.assertRegex(command, r'(?i)^"?[^"]*pythonw\.exe"? ')
        subprocess.run(command, timeout=30, check=True)  # what Windows does at logon
        self.assertTrue(self.service("enable"))
        self.assertIsNone(self.service("disable", "--now"))
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.KEY) as key, self.assertRaises(FileNotFoundError):
            winreg.QueryValueEx(key, "csw " + self.UNIT)


if __name__ == "__main__":
    unittest.main()
