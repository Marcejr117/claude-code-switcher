"""csw open / csw sessions. Synthetic transcripts and processes only."""
import io
import json
import os
from pathlib import Path
import re
import unittest
from unittest.mock import patch

import test_csw

csw = test_csw.csw
sessions = csw.sessions_module()
ONE, TWO, BOT = "aaaa1111-0000-0000-0000-000000000001", "bbbb2222-0000-0000-0000-000000000002", "cccc3333-0000-0000-0000-000000000003"


class SessionsTest(unittest.TestCase):
    def setUp(self):
        test_csw.ProfilesTest.setUp(self)
        self.addCleanup(os.chdir, os.getcwd())  # runs before the temporary directory goes away
        csw.switch("claude")
        self.work = csw.ROOT / "my_work"
        self.work.mkdir()
        self.transcript(ONE, "Página de velas", self.work, cwd_now=csw.ROOT)
        self.transcript(TWO, "Minecraft (2)", self.work, model="gpt-5.6-sol")
        self.transcript(BOT, "headless", self.work, entrypoint="sdk-cli")
        patched = patch.object(csw, "sessions_module", return_value=sessions)
        patched.start()
        self.addCleanup(patched.stop)

    def transcript(self, identifier, title, folder, cwd_now=None, model="claude-opus-5-5", entrypoint="cli", store=None):
        path = (store or csw.ROOT) / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(folder)) / f"{identifier}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = [{"type": "user", "cwd": str(folder), "entrypoint": entrypoint},
                {"type": "assistant", "cwd": str(cwd_now or folder), "message": {"model": model}},
                {"type": "custom-title", "customTitle": title}]
        path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        return path

    def running(self, identifier, kind):
        directory = csw.ROOT / "sessions"
        directory.mkdir(exist_ok=True)
        csw.write_json(directory / "1.json", {"pid": os.getpid(), "procStart": sessions.portable.process_start(os.getpid()),
                                              "sessionId": identifier, "kind": kind, "jobId": identifier[:8]})

    def open(self, *args):
        with patch.object(csw, "exec_claude", return_value=0) as launch, patch("builtins.print"):
            csw.main(["open", *args])
        return launch.call_args.args[1][1:]

    def test_resumes_in_its_own_folder_from_anywhere_keeping_its_model(self):
        for query in ("aaaa1111", "pagina VELAS", ONE):  # accents and case do not matter
            os.chdir(csw.ROOT)
            self.assertEqual(self.open(query, "--chrome"), ["--resume", ONE, "--chrome"])
            self.assertEqual(Path.cwd().resolve(), self.work.resolve())

    def test_a_model_of_another_provider_is_replaced(self):
        arguments = self.open("minecraft")
        self.assertEqual(arguments[:3], ["--resume", TWO, "--model"])
        self.assertNotIn("gpt", arguments[3])

    def test_background_session_is_attached_or_stopped_first(self):
        self.running(ONE, "bg")
        self.assertEqual(self.open("velas"), ["attach", "aaaa1111"])
        with patch.object(sessions.subprocess, "call", return_value=0) as stop:
            self.assertEqual(self.open("velas", "--stop"), ["--resume", ONE])
        self.assertEqual(stop.call_args.args[0][1:], ["stop", "aaaa1111"])
        with patch.object(sessions.subprocess, "call", return_value=1), self.assertRaisesRegex(ValueError, "No se pudo parar"):
            self.open("velas", "--stop")

    def test_session_open_in_another_terminal_is_not_duplicated(self):
        self.running(ONE, "interactive")
        with self.assertRaisesRegex(ValueError, "otra terminal"):
            self.open("velas")
        self.assertIn("--fork-session", self.open("velas", "--fork-session"))

    def test_opens_on_another_account_with_a_model_it_has(self):
        def opened(*args):
            with patch.object(csw, "run_claude", return_value=0) as run, patch("builtins.print"):
                csw.main(["open", *args])
            return run.call_args.args[0]
        self.assertEqual(opened("velas", "--with", "codex", "--chrome"),
                         ["codex", "--", "--resume", ONE, "--model", "gpt-5.6-sol", "--chrome"])
        self.assertEqual(Path.cwd().resolve(), self.work.resolve())
        profile = csw.read_json(csw.resolve("codex"))  # a default model the account no longer has
        csw.write_json(csw.resolve("codex"), {**profile, "model": "gpt-gone", "env": {**profile["env"], "ANTHROPIC_MODEL": "gpt-gone"}})
        self.assertIn("gpt-5.6-sol", opened("velas", "--with", "codex"))
        self.assertEqual(opened("velas", "--with", "claude")[-1], "claude-opus-5-5")  # its own model stays
        self.assertEqual(opened("velas", "--with", "codex", "--model", "gpt-x")[-2:], ["--model", "gpt-x"])
        self.running(ONE, "bg")
        with self.assertRaisesRegex(ValueError, "--stop"):
            opened("velas", "--with", "codex")
        with self.assertRaisesRegex(ValueError, "Indica la cuenta"):
            opened("velas", "--with")

    def test_opening_on_an_isolated_account_brings_the_session_to_its_store(self):
        csw.write_json(csw.ROOT / "settings.json.CLAUDE.work.bak", self.native)
        with patch.object(csw, "run_claude", return_value=0), patch("builtins.print"):
            csw.main(["open", "velas", "--with", "claude:work"])
        self.assertEqual(len(list((csw.ROOT / "accounts/claude/work/projects").glob(f"*/{ONE}.jsonl"))), 1)

    def test_a_reused_pid_does_not_count_as_running(self):
        self.running(ONE, "bg")
        record = csw.read_json(csw.ROOT / "sessions/1.json")
        csw.write_json(csw.ROOT / "sessions/1.json", {**record, "procStart": "1"})
        self.assertEqual(self.open("velas"), ["--resume", ONE])

    def test_session_of_an_isolated_account_is_brought_to_the_main_store(self):
        store = csw.ROOT / "accounts/claude/work"
        identifier = "dddd4444-0000-0000-0000-000000000004"
        source = self.transcript(identifier, "Aislada", self.work, store=store)
        self.assertEqual(self.open("aislada"), ["--resume", identifier])
        copied = csw.ROOT / "projects" / source.parent.name / source.name
        self.assertEqual(copied.read_bytes(), source.read_bytes())

    def test_list_hides_headless_runs_and_ambiguity_never_guesses(self):
        with patch("sys.stdout", new=io.StringIO()) as output:
            csw.main(["sessions"])
        self.assertIn("Minecraft (2)", output.getvalue())
        self.assertNotIn("headless", output.getvalue())
        with patch.object(sessions.sys.stdin, "isatty", return_value=False, create=True), self.assertRaisesRegex(ValueError, "una sola"):
            self.open()
        with self.assertRaisesRegex(ValueError, "Ninguna sesión"):
            self.open("no existe")


if __name__ == "__main__":
    unittest.main()
