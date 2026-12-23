"""When a session counts as working. All accounts and credentials are synthetic."""
import json
import os
import unittest
from unittest.mock import patch

import test_csw

csw = test_csw.csw

hot = csw.hot_module()


class HotTest(unittest.TestCase):
    def setUp(self):
        test_csw.ProfilesTest.setUp(self)
        self.directory = csw.ROOT / "hot-sessions/0123456789ab"
        self.directory.mkdir(parents=True, mode=0o700)
        self.catalog = [{"model": "deepseek-v4-pro", "label": "Pro"}, {"model": "deepseek-flash", "label": "Flash"}]
        self.state = {"version": 1, "id": self.directory.name, "owner_pid": os.getpid(),
                      "owner_start": hot.process_identity(os.getpid()), "status": "running",
                      "profile": csw.ALIASES["deepseek"], "label": "deepseek", "provider": "DeepSeek",
                      "catalog": self.catalog, "model": "deepseek-v4-pro[1m]", "phase": "ready",
                      "revision": 1, "busy": False, "agents": [], "cwd": "/tmp", "auth_error": None}
        csw.write_json(self.directory / "state.json", self.state)

    def read_state(self):
        return csw.read_json(self.directory / "state.json")

    def goal_history(self, attachments):
        transcript = self.directory / "projects/fixture/session.jsonl"
        transcript.parent.mkdir(parents=True, exist_ok=True)
        csw.atomic_write(transcript, "".join(json.dumps({"type": "attachment", "attachment": item}) + "\n" for item in attachments))
        state = self.read_state()
        state.update(transcript_path=str(transcript), prompt_seen=True)
        csw.write_json(self.directory / "state.json", state)
        return transcript

    def test_goal_clear_achievement_and_impossible_release_switching(self):
        for final in ({"met": True, "sentinel": True}, {"met": True}, {"met": False, "failed": True}):
            with self.subTest(final=final):
                self.goal_history([{"type": "goal_status", "met": False, "sentinel": True},
                                   {"type": "goal_status", **final}])
                self.assertFalse(hot.goal_active(self.read_state()))
                hot.ensure_switch_idle(self.read_state())

    def test_goal_parser_ignores_sidechains_and_quoted_user_text(self):
        transcript = self.goal_history([])
        records = [
            {"type": "user", "message": {"content": {"type": "goal_status", "met": False}}},
            {"type": "attachment", "isSidechain": True, "attachment": {"type": "goal_status", "met": False}},
        ]
        csw.atomic_write(transcript, "".join(json.dumps(x) + "\n" for x in records))
        self.assertFalse(hot.goal_active(self.read_state()))

    def test_missing_goal_history_fails_closed_after_a_prompt(self):
        state = self.read_state()
        state.update(transcript_path=str(self.directory / "missing.jsonl"), prompt_seen=True)
        with self.assertRaisesRegex(ValueError, "goal"):
            hot.goal_active(state)
        self.assertFalse(hot.goal_active({**state, "prompt_seen": False}))

    def test_incomplete_goal_history_never_means_idle(self):
        transcript = self.goal_history([{"type": "goal_status", "met": True}])
        with transcript.open("a") as stream:
            stream.write('{"type":"attachment"')
        with self.assertRaisesRegex(ValueError, "actualizando"):
            hot.goal_active(self.read_state())

    def test_session_identity_ignores_reused_or_dead_pids(self):
        self.assertTrue(hot.running(self.state))
        self.assertFalse(hot.running({**self.state, "owner_start": "different"}))
        self.assertFalse(hot.running({**self.state, "owner_pid": -1}))

    def test_live_child_remains_registered_if_supervisor_exits(self):
        state = {**self.state, "owner_pid": -1, "claude_pid": os.getpid(), "claude_start": hot.process_identity(os.getpid())}
        self.assertTrue(hot.running(state))
        self.assertFalse(hot.running({**state, "claude_start": "reused"}))
        self.assertFalse(hot.running({**state, "status": "closed"}))

    def test_idle_background_job_releases_a_turn_that_never_reported_stop(self):
        root = self.directory / "claude"
        transcript = root / "projects" / "proj" / "0c239207-full-session-id.jsonl"
        transcript.parent.mkdir(parents=True)
        csw.atomic_write(transcript, "")
        job = root / "jobs" / "0c239207" / "state.json"
        job.parent.mkdir(parents=True)
        state = {"busy": True, "busy_since": 100.0, "agents": [], "transcript_path": str(transcript)}

        def write(tempo, tasks, when):
            csw.write_json(job, {"tempo": tempo, "inFlight": {"tasks": tasks, "queued": 0},
                                 "updatedAt": hot.datetime.fromtimestamp(when, hot.timezone.utc).isoformat()})
        for tempo, tasks, when in (("busy", 0, 200), ("idle", 1, 200), ("idle", 0, 50)):
            write(tempo, tasks, when)
            with self.subTest(tempo=tempo, tasks=tasks, when=when), self.assertRaisesRegex(ValueError, "trabajando"):
                hot.ensure_model_switch_idle(dict(state))
        write("idle", 0, 200)
        hot.ensure_model_switch_idle(state)
        self.assertFalse(state["busy"])

    def test_picker_can_cancel_without_writes(self):
        before = csw.LIVE.read_bytes()
        with patch("builtins.input", return_value="q"):
            self.assertIsNone(hot.choose_profile(csw))
        self.assertEqual(before, csw.LIVE.read_bytes())

    def test_default_menu_opens_guided_home_in_a_terminal(self):
        ui = csw.ui_module()
        with patch.object(csw.sys.stdin, "isatty", return_value=True), patch.object(csw, "ui_module", return_value=ui), patch.object(ui, "home", return_value=0) as menu:
            self.assertEqual(csw.main([]), 0)
        menu.assert_called_once()

    def test_noninteractive_listing_never_opens_the_menu(self):
        with patch.object(csw.sys.stdin, "isatty", return_value=False), patch.object(csw, "show_list") as listing:
            csw.main([])
        listing.assert_called_once()


if __name__ == "__main__":
    unittest.main()
