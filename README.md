# csw — Claude Code profile & provider switcher

`csw` manages multiple Claude Code configurations as switchable profiles: Claude
subscriptions, direct Anthropic-compatible APIs (Z.ai/GLM, DeepSeek, OrcaRouter,
or any other), and proxied Codex/Cursor accounts. Each profile keeps its own
models, API keys, context windows, and subagent settings — one command swaps the
live `settings.json`, and running sessions pick up the change without a restart.

```
$ csw list
>  1  claude:ana        Claude sub claude-opus-5-5
   2  claude:work       Claude sub claude-fable-5-2
   3  codex:personal    Codex      gpt-6.2-astra
   4  deepseek:main     DeepSeek   deepseek-v4-pro
$ csw 4
settings.json → DeepSeek (main) (DeepSeek)
Los Claude abiertos lo recargan solos en unos segundos; si su modelo no es de esta cuenta, usa /model.
```

## How it works

- Claude Code reads its configuration from `~/.claude/settings.json`. `csw`
  stores each profile as `settings.json.<BACKEND>.<name>.bak` and atomically
  swaps that file, marking the active one in `.settings-active`.
- **Hot switching**: hooks (`csw shared-hook`, `csw inherit-hook`) synchronize
  the live session — a model or account change applies to the running Claude
  Code instance on the next request, no restart needed.
- **Model catalogs**: `csw models <profile>` lists what the provider actually
  offers (queried from each provider's API, cached for an hour). Codex
  profiles mirror the Codex CLI `/model` list of the signed-in account
  (`~/.codex/models_cache.json`), falling back to the proxy's list. Selecting a
  model via `csw model` or the `/model` picker keeps profiles in sync.
- **Context windows**: known 1M-token models are tagged `[1m]`; smaller
  documented windows are enforced via `CLAUDE_CODE_MAX_CONTEXT_TOKENS`, with
  auto-compaction set at 75% of the window. Unknown models stay on Claude
  Code's native defaults.
- **Subagents**: under Claude, agents keep the model and effort they ask for.
  Other providers do not know Claude's model names, so there agents inherit
  the session's live `/model` and `/effort`.

API keys live only in the profile files under `~/.claude`, created with mode
`0600` and prompted hidden. Nothing is sent anywhere except the provider you
configured.

## Install

Requirements: [Claude Code](https://claude.com/claude-code) and Python 3.11 or
newer (Windows: `winget install Python.Python.3.12`). Log in to Claude Code
once before installing, so csw can register that account.

Windows (PowerShell):

```powershell
irm https://raw.githubusercontent.com/Marcejr117/claude-code-switcher/main/install.ps1 | iex
```

Linux:

```sh
curl -fsSL https://raw.githubusercontent.com/Marcejr117/claude-code-switcher/main/install.sh | bash
```

That is all. The installer puts `csw` in `~/.local/bin` (and adds it to the
`PATH` on Windows), then runs `csw init`, which registers the Claude account you
are logged into as `claude:<user part of its email>`. Run the same line again to
update csw.

For Codex or Cursor accounts you also need
[claude-code-proxy](https://github.com/raine/claude-code-proxy). Add it with the
proxy option, which downloads its official build and checks its SHA-256:

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/Marcejr117/claude-code-switcher/main/install.ps1))) -WithProxy
```

```sh
curl -fsSL https://raw.githubusercontent.com/Marcejr117/claude-code-switcher/main/install.sh | bash -s -- --with-proxy
```

From a clone, `.\install.ps1 [-WithProxy]` or `./install.sh [--with-proxy]` does
the same with the local files.

### Windows notes

- Claude Code runs the csw hooks through Git Bash, which it already needs.
- Background services (DeepSeek adapter, Codex/Cursor proxy) run as detached
  processes instead of systemd units; pid and log files live in
  `~/.claude/services`, and `enable` adds a per-user logon entry
  (`HKCU\...\Run`, no admin, no console window).
- File modes (`0600`) do not apply; profiles rely on the user profile ACL.
- `csw rm` cannot see the environment of Claude sessions started without csw,
  so close those yourself before removing an account.

### Optional extras in `contrib/`

- `statusline.sh`: a status line showing provider · profile · model · context.
- `systemd/`: user units for the proxy on Linux (installed with `--with-proxy`).

## Quickstart

```sh
csw list                       # your accounts, numbered; > marks the selected one
csw 2                          # switch every Claude Code session to account 2
csw codex                      # or by name, when only one account matches
csw run deepseek               # open one session on an account, leave the rest alone

csw add claude work            # another Claude subscription (browser login, once)
csw add codex personal         # ChatGPT subscription via the proxy (device code)
csw add deepseek main          # API-key providers ask for the key, hidden
csw add glm main
csw add orcarouter main

csw open                       # pick any Claude Code session, of any folder, and open it
csw open velas --chrome        # or by part of its name, or its id; options go to Claude
csw open velas --with codex    # go on with it on another account
csw sessions [text]            # list or search them

csw rename <account> <name>    # rename an account
csw doctor                     # what each account is missing, with the fix
csw help                       # everything else
```

Open Claude Code as usual (`claude ...`): it uses the selected account. Inside
it, `/model` lists that account's models with their context windows. Switching
with `csw <n>` reaches the sessions already open within a few seconds.

## Any model in any session

```sh
csw router on      # /model lists the models of every account you added
csw router off     # back to one provider per session
```

With the router on, `/model` inside any session switches between Claude, GPT,
DeepSeek and the rest without leaving the conversation, and new sessions, old
ones and background ones behave the same. The session stays a native Claude Code
one, signed in with your claude.ai account, so Claude in Chrome, connectors and
skills keep working whatever model answers. Agents can use another provider than
their parent: a GPT session can launch an Opus agent, and an agent definition may
name `gpt-6.3-astra`.

It is a small local service (127.0.0.1 only, behind a random path). Requests for
Claude models are passed to Anthropic byte for byte with your own login; the
others go to their account with its own key, never with your Claude login, and
rewritten to the plain Messages API. New models show up within the hour.

- Needs a Claude account signed in, also when another provider answers.
- Claude Code turns Remote Control off while a gateway is set.
- With two accounts of one provider, the first one listed serves its models.
- A catalog of hundreds (OrcaRouter) only adds its default to the list; type
  `/model <id>` for the others.

## Opening sessions from anywhere

`csw open` finds a session in every project folder (and in isolated accounts),
moves to the folder it belongs to and opens it on the selected account:

- still running in the background: it attaches to it. If that hangs at
  "opening", `csw open <id> --stop` stops the background copy and resumes the
  conversation in this terminal;
- closed: it resumes it, keeping its model, or with the selected account's one
  when the session last ran on another provider. This also opens the sessions
  Claude Code refuses to restart in the background ("No LLM gateway");
- open in another terminal: it says so instead of opening it twice.

`--with <account>` resumes it on that account and leaves the selected one alone.
Opening it from the session list of a `csw run` on another provider does not
work: Claude Code ties a background session to the provider it was created with
and stops with "No LLM gateway".

## Several Claude accounts

`csw add claude <name>` logs the account in once, in the browser. From then on
`csw claude:<name>` (or its number) makes it *the* Claude Code login: its tokens
and account metadata are swapped into `~/.claude/.credentials.json` and
`.claude.json`, and the previous account's renewed login is put back in its own
directory. Nothing is pinned in `settings.json`, so Claude Code keeps renewing
the login itself and everything that needs a real claude.ai login keeps working:
the IDE extension, Claude in Chrome, claude.ai connectors. No second `/login`.

## The browser with other providers

Claude Code only turns Claude in Chrome on with a claude.ai login, so it is off
under GLM, DeepSeek, Codex and the rest. The bridge to the extension still works
as a plain MCP server, so csw registers it as `chrome` (tools `mcp__chrome__*`)
whenever the selected provider is not Claude, and removes it again for Claude,
which has the built-in integration. Navigation, page text and screenshots work;
what the model makes of a screenshot depends on its own image support. The
Claude extension must be installed in Chrome, same as for Claude itself.

The extension pairs with one claude.ai account: it only connects while Chrome is
signed in to claude.ai with the same account as the Claude login csw has
selected, for Claude and for the `chrome` server alike.

## One model directs, others write the code

`csw delegate <account> [task]` hands one self-contained code change to another
account: a fresh headless Claude Code session with no history, memory or hooks
(`--bare`), allowed only to read and edit files, that ends with `OK: …` or
`FAIL: …`. Without a task it reads it from standard input.

The `/delegar` skill, installed with csw, turns any session into the
orchestrator: it reads only what it needs, splits the work into small orders,
sends each one with `csw delegate` (DeepSeek by default), reviews the diff and
rephrases an order that failed, up to twice, before trying another account. So
a session on OrcaRouter can direct while DeepSeek or Codex spend the tokens:

```sh
csw run orcarouter
> /delegar in tienda.py make total() take an optional shipping cost. Executor: deepseek
```

A Claude subscription account cannot use `--bare` (it signs in with OAuth), so
as an executor it still reads your CLAUDE.md.

### For hours: a persistent orchestrator

`csw orchestrate <what you want>` opens Codex CLI with GPT-6.3 Astra in
persistent mode, which keeps working on one task for up to a day. It plans,
writes the tests and judges the result; the code is written by the accounts you
name, through `csw delegate`:

```sh
cd my-project
csw orchestrate "a static site generator. Executors: claude:ana with opus for the code, deepseek for texts"
csw orchestrate --continue      # pick up the last one
```

It first asks which accounts may receive this project's code, because each order
goes to that provider. The `/orquestar` skill it follows agrees verifiable acceptance criteria with you
first, then works on its own branch, one small order at a time, and keeps its
plan and log in `.orquesta/`. Codex stays sandboxed in that folder; its automatic
reviewer decides each command that has to leave it. Persistent mode exists only
in Codex 0.177.3 or newer, with a paid ChatGPT plan, and can use a lot of quota.

`csw delegate` exits with 0 when done, 1 when the change failed and 3 when the
account has run out of quota, and prints the tokens it used.

## Skills and models with other providers

Claude Code loads the claude.ai account's skills only with a claude.ai login.
For other providers csw links the Apache-licensed ones (docx, pdf, pptx, xlsx,
skill-creator); the rest are licensed for Anthropic's services only. `csw run`
adds them to that session under their usual names (`anthropic-skills:docx`).
`/investigar`, installed with csw, does web research with parallel agents on any
provider.

The Codex model list is the one of Codex CLI's `/model`. csw has Codex renew it
(`codex debug models`), so new models appear without opening Codex.

## Subscription proxy (Codex / Cursor, optional)

Codex and Cursor accounts are routed through
[claude-code-proxy](https://github.com/raine/claude-code-proxy) (MIT, third
party — not part of this project). The installers' proxy option downloads its
official release and checks its SHA-256. Each proxy account runs as its own
service (a systemd user unit on Linux, a background process on Windows) with an
isolated config directory, and csw starts it when needed.

**Note:** routing a ChatGPT or Cursor subscription through an unofficial proxy
may violate those providers' terms of service. Use it at your own risk.

## Tests

211 unit tests, all synthetic (no network, no real credentials); they pass on
Linux and Windows (`python` instead of `python3` there):

```sh
cd tests && python3 -m unittest test_csw test_hot test_shared test_ui \
    test_deepseek_compat test_inherit test_cancellation
```

## Disclaimer

This is an independent tool, not affiliated with or endorsed by Anthropic.
Using Claude Code with third-party providers is subject to those providers'
terms and pricing.

## License

[MIT](LICENSE)
