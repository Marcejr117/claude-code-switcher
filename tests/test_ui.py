"""The guided menu: every option runs the command that does it. Temporary accounts only."""
from pathlib import Path
import re
import unittest
from unittest.mock import patch

import test_csw

csw = test_csw.csw
ui = csw.ui_module()


class MenuTest(test_csw.Accounts):
    def home(self, *answers):
        """(commands the menu ran, what it printed) after answering that and leaving."""
        commands = []
        with patch("builtins.input", side_effect=[*answers, ""]), patch("builtins.print", return_value=None) as printed:
            api = csw.api()
            api.main = commands.append
            self.assertEqual(ui.home(api), 0)
        return commands, "\n".join(str(call.args[0]) for call in printed.call_args_list if call.args)

    def pick(self, *answers):
        rows = [{"model": f"gpt-{number:02}", "label": f"Model {number}"} for number in range(1, 41)] + [{"model": "big", "label": "Big", "window": 1_000_000}]
        with patch("builtins.input", side_effect=answers), patch("builtins.print", return_value=None) as printed:
            return ui.pick_model(csw.api(), csw.resolve("codex"), rows), "\n".join(str(call.args[0]) for call in printed.call_args_list)

    def test_each_option_runs_its_command(self):
        for answers, command in ((["1"], ["open"]), (["2", "4"], ["deepseek:main"]), (["3", "1"], ["model", "codex:main"]),
                                 (["4", "2", "work"], ["add", "codex", "work"]), (["5", "3"], ["login", "codex:main"]),
                                 (["6", "3", "s"], ["remove", "codex:main"]), (["8"], ["doctor"])):
            with self.subTest(answers=answers):
                self.assertEqual(self.home(*answers)[0], [command])

    def test_cancelling_never_does_anything(self):
        for answers in ([], ["0"], ["2", ""], ["4", "2", ""], ["6", "3", ""], ["6", "3", "n"], ["7"], ["oops", "99"]):
            with self.subTest(answers=answers):
                self.assertEqual(self.home(*answers)[0], [])

    def test_an_error_returns_to_the_menu(self):
        with patch("builtins.input", side_effect=["8", "8", ""]), patch("builtins.print", return_value=None) as printed:
            api = csw.api()
            api.main = unittest.mock.Mock(side_effect=ValueError("Cuenta en uso"))
            ui.home(api)
        self.assertEqual(api.main.call_count, 2)
        self.assertIn("csw: Cuenta en uso", [call.args[0] for call in printed.call_args_list])

    def test_only_accounts_that_can_come_back_are_offered(self):
        self.csw("remove", "codex")
        archive = next((csw.ROOT / "removed-accounts").iterdir())
        (csw.ROOT / "removed-accounts/already-restored").mkdir()
        csw.write_json(csw.ROOT / "removed-accounts/already-restored/metadata.json", {"label": "old"})
        commands, text = self.home("7", "1")
        self.assertEqual(commands, [["restore", archive.name]])
        self.assertNotIn("already-restored", text)

    def test_a_model_is_picked_by_number_name_or_search(self):
        self.assertEqual(self.pick("2")[0], "gpt-02")
        self.assertEqual(self.pick("big[1m]")[0], "big[1m]")
        self.assertEqual(self.pick("MODEL 3", "1")[0], "gpt-03")
        self.assertEqual(self.pick("nothing", "1")[0], "gpt-01")
        model, text = self.pick("")
        self.assertIsNone(model)
        self.assertIn("gpt-30", text)
        self.assertNotIn("gpt-31", text)
        self.assertIn("11 más", text)

    def test_the_help_names_every_command_and_only_real_ones(self):
        self.assertEqual(self.csw("help")[1].strip(), ui.HELP.strip())
        shown = set(re.findall(r"csw ([a-z]+)", ui.HELP)) - {"codex"}  # an account
        source = Path(test_csw.CSW_PATH).read_text(encoding="utf-8")
        real = set(re.findall(r'"([a-z]+)"', source[source.index("def main(args)"):]))
        self.assertLessEqual(shown, real)
        self.assertEqual({"run", "open", "list", "delegate", "orchestrate", "add", "login", "models", "model", "rename", "remove",
                          "restore", "doctor", "router"}, shown)


if __name__ == "__main__":
    unittest.main()
