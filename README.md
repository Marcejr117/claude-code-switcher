# csw — all your accounts and their models in Claude Code

Claude subscriptions, ChatGPT (Codex), DeepSeek, GLM, OrcaRouter and Cursor, side by side in
[Claude Code](https://claude.com/claude-code). Inside any session, `/model` lists the models of every
account you added and changes from one to another without leaving the conversation.

```
$ csw list
>  1  claude:ana        opus
   2  claude:work       claude-fable-5-2
   3  codex:personal    gpt-6.3-astra
   4  deepseek:main     deepseek-v4-pro[1m]
> es la cuenta con la que arrancan las sesiones nuevas; dentro, /model cambia al modelo de cualquiera.
```

The session stays a normal Claude Code one, signed in with your claude.ai account, so Claude in Chrome,
connectors, skills and agents keep working whatever model answers. The program speaks Spanish.

## Install

You need Claude Code, signed in once (`claude`, then `/login`), and Python 3.11 or newer
(Windows: `winget install Python.Python.3.12`).

Windows (PowerShell):

```powershell
irm https://raw.githubusercontent.com/Marcejr117/claude-code-switcher/main/install.ps1 | iex
```

Linux:

```sh
curl -fsSL https://raw.githubusercontent.com/Marcejr117/claude-code-switcher/main/install.sh | bash
```

That registers the account you are signed in with. **The same line updates csw.**

Codex and Cursor accounts also need [claude-code-proxy](https://github.com/raine/claude-code-proxy). This
line installs it too, from its official release and checking its SHA-256:

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/Marcejr117/claude-code-switcher/main/install.ps1))) -WithProxy
```

```sh
curl -fsSL https://raw.githubusercontent.com/Marcejr117/claude-code-switcher/main/install.sh | bash -s -- --with-proxy
```

From a clone: `.\install.ps1 [-WithProxy]` or `./install.sh [--with-proxy]`.

## Use

Add your accounts once:

```sh
csw add codex personal         # ChatGPT subscription: shows an address and a code
csw add deepseek main          # asks for the API key, hidden; same for glm and orcarouter
csw add claude work            # another Claude subscription, in the browser
```

Then open Claude Code as always, with `claude`, and pick any model with `/model`. The rest is optional:

```sh
csw run codex --chrome         # a session that starts on that account; the options are Claude's own
csw run codex --resume <id>    # go on with a session on it
csw 3                          # new sessions start with account 3 (or: csw codex)
csw open                       # any session, of any folder: pick it from the list
csw open candles --with codex  # find it by its name, and go on with another account
csw                            # your accounts and a menu
csw doctor                     # what each account is missing, and the command that fixes it
csw help                       # everything else
```

An account can be called by its number, its name (`codex:personal`) or any part of the name that only one
has (`codex`, `personal`).

## What belongs to csw

| What | Where |
| --- | --- |
| The program | `~/.local/bin/csw`, `~/.local/share/csw/` |
| Your accounts, one file each, with their key and starting model | `~/.claude/settings.json.<PROVIDER>.<name>.bak` |
| The models of each account | `~/.claude/model-catalogs/` |
| The router: its secret address and its log | `~/.claude/router.key`, `~/.claude/services/` |
| Claude accounts not in use: their login | `~/.claude/accounts/claude/<name>/` |
| Codex and Cursor accounts: their login | `~/.config/claude-code-proxy/accounts/<provider>-<name>/` |
| Removed accounts, until you delete them | `~/.claude/removed-accounts/` |
| Which Claude account is in use, and locks | `~/.claude/.claude-login`, `~/.claude/.csw.lock`, `~/.claude/account-locks/` |
| Two skills | `~/.claude/skills/delegar`, `~/.claude/skills/orquestar` |

In your `settings.json` csw writes the model new sessions start with, when you choose an account, and besides
that only the router's address (`ANTHROPIC_BASE_URL`, plus two empty keys and
the context size), the extra rows of `/model` (`modelPicker`) and a hook that starts the router if it is
down (`csw hook`). Everything else in that file is yours and stays as it is.

Not part of csw: Claude Code, the Claude extension for Chrome, Codex CLI, claude-code-proxy, and any other
skill or hook you have.

If `settings.json` already pointed to another provider, csw keeps a copy of it in
`~/.claude/settings.json.antes-de-csw`.

To remove it: `csw remove` your Codex and Cursor accounts and `csw router off`, which stop their services,
then delete what the table lists. Claude Code stays signed in with the account in use.

## How it works

`csw router` is a small service on your own machine (127.0.0.1 only, behind a random path). Claude Code
sends it every request. Those for Claude models go on to Anthropic byte for byte, with your own login. The
others go to the account that has the model, with that account's key and never with your Claude login,
rewritten to the plain Messages API that other providers implement. So an agent may also use a model of
another provider than the session that launches it.

It turns on with the first account that needs it and starts with the computer. New models show up in
`/model` within the hour. Good to know:

- A Claude account must be signed in, also when another provider answers.
- Claude Code turns Remote Control off while a router is set. `csw router off` leaves Claude Code as if csw
  were not there, with Claude's models only; `csw router on` comes back. While it is off, background
  sessions that went through it stop with `No LLM gateway`: go on with them with `csw open`.
- With two accounts of one provider, the last one you chose with `csw <account>` answers for its models.
  A session opened with `csw run <account>` stays on the one it names.
- Of a provider with hundreds of models (OrcaRouter), `/model` lists only the one you chose with
  `csw model`; write `/model <id>` for any other.

**Several Claude accounts.** `csw claude:work` makes that account *the* login of Claude Code: open sessions,
the IDE extension, Chrome and the connectors move to it, with no second `/login`. `csw run claude:work`
opens one session on it and leaves the others where they are: with its own login and history, a copy of
your settings renewed each time, and the same skills, agents and plugins.

**Scripts.** `csw run deepseek -- --bare -p "…"` runs Claude Code without your login, hooks or memory;
that session can only reach the account it names.

## One model directs, others write the code

The `/delegar` skill turns any session into a director: it reads what it needs, splits the work into small
orders, gives each to another account and reviews the result. The expensive part is paid by that account.

```
> /delegar in shop.py make total() take an optional shipping cost. Executor: deepseek
```

Underneath is `csw delegate <account> [task]`: a new Claude Code session with no history, memory or hooks,
which may only read and edit files and ends with `OK: …` or `FAIL: …`. It exits with 0 when done, 1 when
the change failed and 3 when the account has no quota left. Send a task of several lines through standard
input: on Windows the command line cuts an argument at its first line break.

**For hours.** `csw orchestrate <what you want>`, inside the project's folder, opens Codex CLI with
GPT-6.3 Astra in persistent mode. It plans, writes the tests and judges; the accounts you name write the
code, through `csw delegate`. It asks first which accounts may receive the project's code, agrees with you
on criteria that can be checked, works on its own branch and keeps its plan and log in `.orquesta/`.
`csw orchestrate --continue` picks up the last one. It needs Codex 0.177.3 or newer and a paid ChatGPT plan,
and can use a lot of quota.

## Notes

- Keys and logins are stored in files only your user can read, and are sent only to their own provider.
- Codex and Cursor go through claude-code-proxy, a third-party program. Using a subscription that way may
  be against those providers' terms: that is your decision.
- `"statusLine": {"type": "command", "command": "csw statusline"}` in `settings.json` shows the account,
  model and context of each session.
- On Windows the services are background processes started at logon, with no window and no administrator
  rights; on Linux, systemd user units.

## Tests

They use temporary accounts and local fake providers; no network and no real credentials. Linux and Windows:

```sh
cd tests && python3 -m unittest test_csw test_router test_sessions test_ui
```

## Disclaimer

An independent tool, not affiliated with or endorsed by Anthropic or any other provider.

## License

[MIT](LICENSE)
