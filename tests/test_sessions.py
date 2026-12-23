"""csw open / csw sessions. Synthetic transcripts and processes only."""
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


class SessionsTest(test_csw.Accounts):
    def setUp(self):
        super().setUp()
        self.addCleanup(os.chdir, os.getcwd())  # runs before the temporary directory goes away
        self.enterContext(patch.object(csw, "sessions_module", return_value=sessions))
        self.work = csw.ROOT / "my_work"
        self.work.mkdir()
        self.transcript(ONE, "Página de velas", self.work, cwd_now=csw.ROOT)
        self.transcript(TWO, "Minecraft (2)", self.work, model="gpt-6")
        self.transcript(BOT, "headless", self.work, entrypoint="sdk-cli")

    def transcript(self, identifier, title, folder, cwd_now=None, model="claude-opus-5-5", entrypoint="cli", store=None):
        path = (store or csw.ROOT) / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(folder)) / f"{identifier}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = [{"type": "user", "cwd": str(folder), "entrypoint": entrypoint},
                {"type": "assistant", "cwd": str(cwd_now or folder), "message": {"model": model}},
                {"type": "custom-title", "customTitle": title}]
        path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        return path

    def running(self, identifier, kind, store=None, **extra):
        directory = (store or csw.ROOT) / "sessions"
        directory.mkdir(exist_ok=True)
        csw.write_json(directory / "1.json", {"pid": os.getpid(), "procStart": sessions.portable.process_start(os.getpid()),
                                              "sessionId": identifier, "kind": kind, "jobId": identifier[:8], **extra})

    def test_resumes_in_its_own_folder_from_anywhere_keeping_its_model(self):
        for query in ("aaaa1111", "pagina VELAS", ONE):  # accents and case do not matter
            os.chdir(csw.ROOT)
            self.assertEqual(self.opened("open", query, "--chrome")[0], ["--resume", ONE, "--chrome"])
            self.assertEqual(Path.cwd().resolve(), self.work.resolve())

    def test_the_model_of_another_account_needs_the_router(self):
        self.assertEqual(self.opened("open", "minecraft")[0], ["--model", "opus", "--resume", TWO])  # Claude alone does not have it
        self.csw("router", "on")
        self.assertEqual(self.opened("open", "minecraft")[0], ["--resume", TWO])

    def test_background_session_is_attached_or_stopped_first(self):
        self.running(ONE, "bg")
        self.assertEqual(self.opened("open", "velas")[0], ["attach", "aaaa1111"])
        with patch.object(sessions.subprocess, "call", return_value=0) as stop:
            self.assertEqual(self.opened("open", "velas", "--stop")[0], ["--resume", ONE])
        self.assertEqual(stop.call_args.args[0][1:], ["stop", "aaaa1111"])
        with patch.object(sessions.subprocess, "call", return_value=1), self.assertRaisesRegex(ValueError, "No se pudo parar"):
            self.csw("open", "velas", "--stop")

    def test_session_open_in_another_terminal_is_not_duplicated(self):
        self.running(ONE, "interactive")
        with self.assertRaisesRegex(ValueError, "otra terminal"):
            self.csw("open", "velas")
        self.assertIn("--fork-session", self.opened("open", "velas", "--fork-session")[0])

    def test_opens_on_another_account_with_a_model_it_has(self):
        self.assertEqual(self.opened("open", "velas", "--with", "codex", "--chrome")[0], ["--model", "gpt-6", "--resume", ONE, "--chrome"])
        self.assertEqual(Path.cwd().resolve(), self.work.resolve())
        self.assertEqual(self.opened("open", "velas", "--with", "deepseek")[0][:2], ["--model", "deepseek-v4-pro[1m]"])
        self.assertEqual(self.opened("open", "velas", "--with", "codex", "--model", "gpt-7")[0], ["--resume", ONE, "--model", "gpt-7"])
        self.csw("model", "codex", "gpt-7")
        self.assertEqual(self.opened("open", "minecraft", "--with", "codex")[0], ["--model", "gpt-6", "--resume", TWO])  # its own one stays
        self.assertEqual(self.opened("open", "velas", "--with", "claude:main")[0], ["--resume", ONE])
        self.assertEqual(self.opened("open", "minecraft", "--with", "claude:main")[0], ["--model", "opus", "--resume", TWO])
        self.running(ONE, "bg")
        with self.assertRaisesRegex(ValueError, "--stop"):
            self.csw("open", "velas", "--with", "codex")
        with self.assertRaisesRegex(ValueError, "Indica la cuenta"):
            self.csw("open", "velas", "--with")

    def test_run_resumes_with_the_last_model_only_if_that_account_has_it(self):
        self.csw("model", "codex", "gpt-7")
        for account, session, model in (("codex", TWO, ["--model", "gpt-6"]), ("codex", ONE, ["--model", "gpt-7"]), ("claude:main", ONE, []),
                                        ("claude:main", TWO, ["--model", "opus"]), ("deepseek", TWO, ["--model", "deepseek-v4-pro[1m]"])):
            with self.subTest(account=account, session=session):
                self.assertEqual(self.opened("run", account, "--chrome", "--resume", session)[0], [*model, "--chrome", "--resume", session])
        self.assertEqual(self.opened("run", "codex", "--continue")[0], ["--model", "gpt-7", "--continue"])  # unknown: at least that account
        self.assertEqual(self.opened("run", "claude:main", "-c")[0], ["-c"])
        with patch.object(csw, "run_child", return_value=0):  # it only talks of the model when it is the one to choose it
            self.assertIn("La sesión usaba gpt-6; sigue con opus", self.csw("run", "claude:main", "--resume", TWO)[1])
            self.assertEqual(self.csw("run", "claude:main", "--resume", TWO, "--model", "sonnet"), (0, ""))

    def test_the_last_model_is_found_behind_what_claude_saves_after_it(self):
        path = next(csw.ROOT.glob(f"projects/*/{TWO}.jsonl"))
        noise = [{"type": "assistant", "isSidechain": True, "message": {"model": "claude-haiku-4-5"}},  # an agent
                 {"type": "assistant", "message": {"model": "<synthetic>"}},  # an error
                 {"type": "api-request-blob", "message": {"role": "system", "model": "x", "content": "x" * 5_000_000}}]
        with path.open("a", encoding="utf-8") as stream:
            stream.write("".join(json.dumps(row) + "\n" for row in noise))
        self.assertEqual(sessions.last_model(path), "gpt-6")
        path.write_text("{}\n")
        self.assertIsNone(sessions.last_model(path))

    def test_opening_on_an_isolated_account_brings_the_session_to_its_store(self):
        args, environment = self.opened("open", "velas", "--with", "work")
        store = csw.ROOT / "accounts/claude/work"
        self.assertEqual((args, environment["CLAUDE_CONFIG_DIR"]), (["--resume", ONE], str(store)))
        self.assertEqual(len(list((store / "projects").glob(f"*/{ONE}.jsonl"))), 1)

    def test_an_account_with_a_session_in_the_background_is_not_moved(self):
        store = csw.ROOT / "accounts/claude/work"
        self.transcript(ONE, "Aislada", self.work, store=store)
        self.running(ONE, "bg", store=store)
        for args in (["work"], ["rename", "work", "job"], ["remove", "work"]):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, "segundo plano"):
                self.csw(*args)
        self.assertEqual((self.login(), self.login(store)), ("main-refresh", "work-refresh"))
        (store / "sessions/1.json").unlink()
        self.csw("work")

    def test_session_of_an_isolated_account_is_brought_to_the_main_store(self):
        identifier = "dddd4444-0000-0000-0000-000000000004"
        source = self.transcript(identifier, "Aislada", self.work, store=csw.ROOT / "accounts/claude/work")
        self.assertEqual(self.opened("open", "aislada")[0], ["--resume", identifier])
        copied = csw.ROOT / "projects" / source.parent.name / source.name
        self.assertEqual(copied.read_bytes(), source.read_bytes())

    def test_a_reused_pid_does_not_count_as_running(self):
        self.running(ONE, "bg", procStart="1")
        self.assertEqual(self.opened("open", "velas")[0], ["--resume", ONE])

    def test_list_hides_headless_runs_and_ambiguity_never_guesses(self):
        listing = self.csw("sessions")[1]
        self.assertIn("Minecraft (2)", listing)
        self.assertNotIn("headless", listing)
        for args, message in ((["open"], "una sola"), (["open", "no existe"], "Ninguna sesión")):
            with self.assertRaisesRegex(ValueError, message):
                self.csw(*args)


if __name__ == "__main__":
    unittest.main()
