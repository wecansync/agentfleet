# AgentFleet

AgentFleet installs a fleet of native Claude Code subagents ("lanes") under
`~/.claude/agents/fleet-*.md` and maps each lane to whatever models your
provider offers: a Claude subscription, an Anthropic API key, or any
Anthropic-compatible gateway whose models are discovered from `GET /v1/models`.

It also installs a routing hook, a model-sync startup hook, a context-budget
hook, a privacy-safe status line, a short delegation policy in
`~/.claude/rules/agentfleet.md`, the `/fleet-setup` and `/fleet-suggest` skills,
and a local Claude Code mods catalog with `fleet-status`, `lane-guard`,
`token-weather`, `session-info` and `brain` on by default. Everything lives under your home directory; no root or admin access is
required. AgentFleet never edits your own `~/.claude/CLAUDE.md`.

By default Claude works on your task directly, uses a lane only for large
work, and agrees on the approach with you before large, unclear or risky
tasks. See [Work style](#work-style).

Version: **2.36.1** — MIT license. See [LICENSE](LICENSE). See [CHANGELOG.md](CHANGELOG.md) for release history.

> AgentFleet is an independent project by WeCanSync. It is not affiliated with
> or endorsed by Anthropic. Claude and Claude Code are trademarks of Anthropic.

---

## Requirements

- Claude Code
- Python 3.10+ (on Windows, one installed with `uv python install` is found even when it is not on PATH)
- Node.js 18+

---

## Optional Context Mode pilot

Context Mode reduces large tool outputs by indexing them locally and returning
selected excerpts. It is an upstream plugin, not part of AgentFleet's MIT bundle,
and is **off by default**. No new setup question is added.

```sh
agentfleet config context-mode on
agentfleet config context-mode status
agentfleet config context-mode off
```

Enabling installs the upstream `mksglu/context-mode` marketplace plugin. Restart
Claude Code and run `/context-mode:ctx-doctor`. Disabling keeps the plugin and its
indexed data, but turns it off. The command warns when Node.js 22.5+ is not detected; upstream also documents a separate
Bun setup. AgentFleet's normal Node.js minimum is unchanged.

Enabling is user-scoped. Project or organization settings can override that
state; `status` reports the user installation, not every session's effective policy.

Use it initially in the main conversation for large logs, documentation and
MCP-heavy work. With lane-guard enabled, lanes may use Context Mode's search and
stats tools only; execution, indexing, fetching, upgrades, deletion and unknown
Context Mode tools are blocked. Use native tools in lanes; from lane-guard 1.4.0
the block message names the one to use instead (Read, Grep, Glob or Bash), so a
lane does not spend turns retrying. Without lane-guard,
AgentFleet cannot enforce this boundary. Do not grant Context Mode execution
tools to a lane as a workaround.

Context Mode's routing hooks may ask lanes to use tools they cannot execute.
If this causes repeated blocked calls, disable Context Mode for that session;
this compatibility release does not promise full lane-level routing support.

The guard recognizes the official Context Mode server names, not arbitrary aliases.
Do not rename its MCP server or grant aliased execution tools to lanes. Search
can refresh previously indexed files and access other indexed projects; it is
retrieval-only with respect to code execution, not a strict read-only boundary.

Run a paired pilot before keeping it enabled: use equivalent tasks in separate
clean worktrees, first without and then with Context Mode, keeping the model,
lane assignments and compaction settings fixed. Disable JEV for the comparison.
Record total input/output and cache tokens (`/brain`), wall-clock time,
compactions, blocked calls, test results and correctness. Repeat in both orders
and include Windows plus a session that changes directory. Upstream's advertised
output-size reductions are not measured total-session token or cost savings.
No such savings have been established by AgentFleet yet.

The plugin adds execution tools and lifecycle hooks and stores indexed data
locally. Its execution processes can inherit CLI credentials; “sandbox” is not
an assurance of OS-level isolation. Upstream updates and ELv2 licensing remain
upstream-managed; AgentFleet does not vendor or relicense the plugin. See the
[upstream project](https://github.com/mksglu/context-mode) and
[license](https://github.com/mksglu/context-mode/blob/main/LICENSE).

### Local CI (`agentfleet ci`)

When hosted CI is slow or unavailable (for example, a GitHub account locked
for billing), run the tests on your own machine and post the result to the
pull request as the commit status `agentfleet/tests`:

```sh
git push                     # GitHub must have the commit first
agentfleet ci                # run the tests, then post success or failure
agentfleet ci --run "npm test"
agentfleet ci --no-status    # run the tests without posting
agentfleet ci --php 8.3 --memory-limit 1G --env COMPOSER_PROCESS_TIMEOUT=0
agentfleet ci --repo OWNER/NAME
```

Options for the test run:

- `--php VERSION|PATH`: run the tests with this PHP, for machines with several
  versions. `8.3` finds `php8.3` or Homebrew's `php@8.3`; a path is used as given.
  A `php` that runs it is put first on `PATH`, so `composer`, `php artisan` and
  `vendor/bin` scripts all use it.
- `--memory-limit SIZE`: PHP's `memory_limit` for the tests (`1G`, `-1`), added
  through `PHP_INI_SCAN_DIR` after PHP's own ini files. A `memory_limit` set in
  `phpunit.xml` still wins.
- `--env NAME=VALUE`: an extra environment variable for the tests; repeatable.
  `COMPOSER_PROCESS_TIMEOUT=0` lifts Composer's 300-second limit on `composer test`.
- `--repo OWNER/NAME`: the repository to post to. By default it is the
  repository the branch pushes to, so a fork with an `upstream` remote posts to
  the fork, not to the upstream project.

The PHP version and memory limit appear in the posted status's description.

The test command comes from `--run`, or the first line of a committed
`.agentfleet-ci` file, or the project: `npm test` (or `pnpm`, `yarn`, `bun`),
`composer test`, `vendor/bin/phpunit`, `php artisan test`, `make test`,
`go test ./...`, `cargo test`, or pytest/unittest. It runs through your shell
with your permissions, as `npm test` would.

A status is posted only for a commit with no uncommitted changes that GitHub
already has, and only if the same commit is still checked out when the tests
finish. It needs `gh` signed in with write access to the repository. The status
says the tests passed on the machine that ran them, not on a neutral runner.
When it posts, `.agentfleet-ci` is read from the commit, not the disk. Git-ignored
files (such as `node_modules` or a local `.env`) still take part in the run.
To require it before merging, add `agentfleet/tests` to the branch protection's
required status checks. The policy tells Claude to run it after pushing a pull
request branch instead of waiting for hosted CI; lanes may run only
`agentfleet ci --no-status`. lane-guard blocks the posting forms it can recognise
by name; that check is best-effort, not a sandbox.

[Boat](https://docs.boat.dev/quickstart) (paid cloud sandboxes) is offered in
`/fleet-suggest` for repositories with GitHub workflows. It is off unless you
pick it, needs a card and a browser sign-in, and copies your repository to its
machines. Its own CI recipe runs inside GitHub Actions.

### Computer use (optional, off by default)

[Open Computer Use](https://github.com/ifuryst/open-computer-use) (MIT) lets
Claude read and operate apps on this computer's desktop: macOS 14+, Windows,
and Linux with a signed-in desktop session (experimental upstream). It reads
apps through the operating system's accessibility tree and runs locally over
stdio. AgentFleet never installs or turns it on by itself:

```sh
npm install -g open-computer-use@1.1.4   # once per computer
agentfleet config computer-use on        # registers its MCP server for your user scope
agentfleet config computer-use status
agentfleet config computer-use off       # removes the registration; the package stays
```

Restart Claude Code after `on` or `off`. On macOS, grant Accessibility and Screen
Recording when asked. Leave its Locked Use mode and `ocu js` off: the first
unlocks a locked Mac, the second runs arbitrary JavaScript.

Use it from the main session, where you can see it. Lanes never get its MCP
tools, and from lane-guard 1.6.0 a lane that runs the `ocu` command is blocked.
lane-guard cannot see clicks or keystrokes, so it cannot check what the tools
do in other apps. The policy keeps it to the apps the task needs, away from
password managers, banking and private conversations, and asks before it sends,
buys, deletes or submits anything.

For phones, [Mobile MCP](https://github.com/mobile-next/mobile-mcp) (Apache-2.0)
drives emulators, simulators and USB-connected phones through adb or Xcode. It
is also off by default. Turn it on for every project with
`agentfleet config mobile-mcp on` (`off`, `status`), or for one app through
`/fleet-suggest`, which offers it to React Native, Expo, Flutter, Capacitor,
Cordova and native Android or iOS projects. Both run the pinned 1.0.16 with npx
and its anonymous telemetry off.

### Web search for research lanes (Exa, on for new installs)

Claude Code's built-in WebSearch runs on Anthropic's own search service, so it
is missing when Claude Code goes through Amazon Bedrock or a third-party
gateway. Without it the `fleet-research-web` lane cannot search. A new install
therefore registers [Exa's hosted MCP](https://github.com/exa-labs/exa-mcp-server)
(`https://mcp.exa.ai/mcp`), and the lane uses it when WebSearch is missing.

- **No account to start:** it works without signing in, up to Exa's small free
  limit. For a higher limit, open `/mcp`, select **exa** and sign in (a free
  account, no card). Claude Code keeps the sign-in; AgentFleet handles no keys.
- **What leaves your computer:** search queries and the pages Claude asks Exa to
  read go to Exa. Turn it off with `agentfleet config exa off`.
- **Existing installs:** an update does not add it. `agentfleet doctor` tells
  you when your provider lacks WebSearch and Exa is not set up; turn it on with
  `agentfleet config exa on` (`off`, `status`).

Free search tools that need no account were tested and left out: DuckDuckGo,
Bing, Brave and Startpage block automated searches, and RustXNG's keyless
engines found the right page for 3 of 10 developer questions.

### Trello MCP (optional, off by default)

[Atlassian's official Trello MCP](https://support.atlassian.com/trello/docs/connect-trello-to-ai-assistants-with-trello-mcp/)
connects Claude Code to boards, lists and cards through `https://mcp.trello.com/v1`.
Authentication uses browser OAuth: no API key, pasted token, Node.js or local
server package. Nothing is registered automatically. Atlassian operates and
updates the remote server; its version cannot be pinned by AgentFleet.

```sh
agentfleet config trello on
agentfleet config trello status
agentfleet config trello off
```

After `on`, open `/mcp`, select **trello**, and authenticate in the browser.
Choose workspaces and permissions on Trello's consent screen. Claude Code
manages OAuth credentials; AgentFleet handles no keys or tokens. Registration
status `on` means registered, not authenticated. Start with read permissions
for the first board-list test.

Access respects both the authorized workspace scope and your current Trello
permissions, not every workspace on your account automatically. Atlassian's
setup guide describes selecting multiple workspaces; its repository and
troubleshooting guide still describe one per connection. The consent screen
is the authority for what your account currently supports. To add newly
accessible workspaces or change permissions, disconnect and reauthenticate
through `/mcp`, selecting the updated scope. Re-list boards to discover newly
accessible boards within that scope; no automatic expansion of OAuth consent
is promised.

Use Trello from the main session and confirm before creating, editing, moving,
archiving or commenting on cards, changing boards, or changing memberships.
Board data is sent to Trello and enters the current model conversation. `off`
removes only the Trello user registration, not necessarily its OAuth grant;
revoke access in your Atlassian account to withdraw authorization. `/fleet-suggest`
offers it when Trello configuration or `TRELLO_` environment key names are found.

The bundled `fleet-trello` skill gives Claude the working rules: read the whole
card (description, comments, activity, labels, members, attachments, related
cards) before acting; show every change and wait for your OK; never move cards
between lists, change members, labels or due dates unless asked; and write
descriptions and comments for non-developers, with no technical details and no
time estimates unless you ask for them.

#### Boards, lists and cards without the MCP

`agentfleet trello` covers what the MCP does for boards, lists and cards, so
Trello keeps working when the MCP is off or not connected. It uses its own
connection (below). Output is compact JSON; boards, lists and cards are given by
link, id or exact name.

```sh
agentfleet trello boards                      # your boards
agentfleet trello board Sportstown            # lists, labels and members
agentfleet trello cards Sportstown --list "To Do"
agentfleet trello card https://trello.com/c/AbCd1234   # everything on one card, comments and activity included
agentfleet trello search "login bug" --board Sportstown
# With write access (login --write); Claude runs these only after you approve the exact change:
agentfleet trello create Sportstown "To Do" "Fix the login page" --desc "..." --due 2027-01-05
agentfleet trello update AbCd1234 --due none --done
agentfleet trello move AbCd1234 Done
agentfleet trello comment AbCd1234 "Ready for review"
agentfleet trello label AbCd1234 add Urgent
agentfleet trello checklist AbCd1234 item QA "Check the Arabic layout"
agentfleet trello list-create Sportstown Review
agentfleet trello board-create "Client X" --workspace WeCanSync
```

Nothing deletes: `archive`, `list-archive` and their `unarchive` and
`list-restore` counterparts are the way to remove and bring back. lane-guard
blocks every change command in lanes. Run `agentfleet trello --help` for all of
them.

#### Reading card attachments

The official MCP lists a card's attachments but returns only names and private
links, never the files. `agentfleet trello` fills that gap:

```sh
agentfleet trello login        # once: Trello's browser consent page, click Allow
agentfleet trello fetch https://trello.com/c/AbCd1234/card-name
agentfleet trello status
agentfleet trello logout       # revokes the token and deletes it
```

The MCP also cannot upload files or assign members. With write access the
helper does both, and Claude runs them only after you approve the exact file or
member (lanes are blocked from them by lane-guard):

```sh
agentfleet trello login --write   # once: read and write access, 30 days
agentfleet trello attach https://trello.com/c/AbCd1234/card-name screenshot.png
agentfleet trello assign https://trello.com/c/AbCd1234/card-name @jane
```

`attach` sends files up to 250 MB (free Trello workspaces allow 10 MB);
`assign` accepts only people who are already members of the card's board.
Without `--write` the connection stays read-only and both commands refuse.

`login` asks for **read-only** access to your boards for 30 days and needs a
browser on the same computer (it listens on `localhost` ports 8767-8771 only
while you click Allow). Claude then runs `fetch`, which saves a card's uploaded
files to a private temporary folder (or `--out DIR`) and Claude reads them.
Limits: 25 MB per file (`--max-mb`), 50 files per card; link attachments are
listed, not downloaded; redirects are refused.

Unlike the MCP sign-in, Trello's file downloads accept only its older
application-key consent, so the grant covers **every board and workspace your
account can read**, not a chosen subset. The key belongs to the public
"AgentFleet Attachments" Trello app and is not a secret; the token is yours.
It is stored in `~/.claude/trello-attachments.json` (mode 0600 on Linux and
macOS; Windows has no equivalent protection) and is sent only to
`api.trello.com`. Works on free Trello plans; Enterprise administrators may
restrict third-party apps. See the [privacy page](https://agentfleet.sync.com.lb/privacy/).

### Code Mode (optional, off by default)

[Code Mode](https://code.claude.com/docs/en/code-mode) is an experimental Claude
Code feature: Claude writes a short JavaScript program, run by the `REPL` tool,
that makes several tool calls, runs independent ones in parallel and returns
only what Claude needs to read. It suits a change repeated across many files, a
search whose results need filtering, or independent commands.

```sh
agentfleet config code-mode on            # sets CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1 in your user settings
agentfleet config code-mode on --review   # also asks you before each program runs
agentfleet config code-mode status
agentfleet config code-mode off           # removes both
```

`on` is refused when it cannot work: through a gateway or proxy
(`ANTHROPIC_BASE_URL` set, which includes every AgentFleet gateway profile), or
on Claude Code older than 2.1.323 (2.1.331 with Bedrock, Vertex or Foundry).
Restart Claude Code after `on` or `off`. While it is on, native computer use,
Claude in Chrome and Remote Control are unavailable, and a program you wait on
stops after ten minutes.

Lanes never use Code Mode: the agent generator never lists `REPL` among a lane's
tools and refuses a tools override that adds it, and from lane-guard 1.8.0 a
lane's `REPL` call is blocked, because lane-guard and the stuck-lane watchdog
can check only one visible tool call at a time. The policy keeps pushes,
merges, deploys and deletions out of programs, as separate visible tool calls.

## Install

**macOS / Linux:**

```bash
curl -fsSL https://agentfleet.sync.com.lb/install.sh | sh
```

**Windows PowerShell:**

```powershell
irm https://agentfleet.sync.com.lb/install.ps1 | iex
```

**One command installs and updates.** On an existing install, run the same
command again or use `agentfleet update`; both keep your installed provider
profile. After a successful install or update in a terminal, the configuration
wizard asks only questions you haven't answered before. Enter keeps the current
value. Skip it with `AGENTFLEET_NO_CONFIGURE=1` or `--no-configure`.

Apply a team preset on update with `AGENTFLEET_PRESET=team.json agentfleet update`
(see [For teams](#for-teams)). Skip the configuration wizard with
`AGENTFLEET_NO_CONFIGURE=1 agentfleet update`. Both variables work with the 2.2.0
CLI and 2.3.0. From 2.3.0, `agentfleet update --preset FILE`, `--yes`, and
`--no-configure` are also available.

The download script fetches `releases/latest.json`, downloads the pinned
release archive, verifies its SHA-256, extracts it to
`~/.local/share/agentfleet/releases/<version>` (Windows:
`%LOCALAPPDATA%\AgentFleet\releases\<version>`), then runs `bin/install.py`.

Pin a version with `AGENTFLEET_VERSION=2.0.0`. Override the host with
`AGENTFLEET_BASE_URL` (https only; http is accepted only for localhost).

From a clone, `./install.sh` (or `install.ps1` / `install.cmd`) does the same.

### First-run wizard

On a fresh interactive install the wizard asks "How should Claude Code reach
its models?":

1. **Claude subscription** (default) — uses Claude Code's own login; lanes map
   to `opus`, `sonnet`, `haiku`.
2. **Anthropic API key** — reads `ANTHROPIC_API_KEY` from the environment.
3. **Custom gateway** — asks for an https URL and the name of the environment
   variable that holds the token (default `AGENTFLEET_GATEWAY_TOKEN`); if
   unset, prompts with hidden input. It then discovers models, shows each
   model's tier, and offers to adjust tiers before installing.

Updates keep the installed profile; `--wizard` explicitly reopens the provider
wizard. The separate configuration wizard runs after terminal installs and
updates, covering work style, auto-compact, JEV, reviewer access, learning, the
status band, lane-guard, automatic updates, and [agent-brain](#agent-brain):
installing it when it is missing and keeping it connected. It then offers the [instruction check](#instruction-check). Run `agentfleet configure` to revisit
every question.

### Automatic updates

Each time Claude Code starts, a quick hook checks at most once a day whether a
newer AgentFleet release exists. A newer release with the same major version
(for example 2.0.3 → 2.1.0) is installed in the background, with the same
checksum verification and backup as a manual update, so new sessions pick it
up. The next session mentions it in one line. A new major version is never
installed automatically; you get a one-time notice to run `agentfleet update`.
The hook never delays startup, and it is skipped for installs made from a git
clone. Background updates never ask questions. If options need review, the
status band says "New AgentFleet options are available: run agentfleet configure
in a terminal."

```bash
agentfleet auto-update status   # enabled?, installed and latest versions, last result
agentfleet auto-update off      # stop automatic updates
agentfleet auto-update on       # turn them back on
```

`AGENTFLEET_AUTO_UPDATE=0` also turns them off (useful in CI). The state lives in
`~/.claude/agentfleet/auto-update.json` and each run's output in
`~/.claude/agentfleet/auto-update.log`.

### Non-interactive flags

```bash
# Gateway example (set the token first, outside shell history):
export MY_GATEWAY_TOKEN=…
curl -fsSL https://agentfleet.sync.com.lb/install.sh | \
  sh -s -- --provider gateway \
            --gateway-url https://gateway.example.com \
            --gateway-token-env MY_GATEWAY_TOKEN
```

| Flag | Effect |
|---|---|
| `--provider native\|anthropic-api\|gateway` | Set the provider without the wizard. |
| `--gateway-url URL` | Gateway base URL (https required outside loopback). |
| `--gateway-token-env NAME` | Environment variable that holds the gateway token. |
| `--enable-model-discovery` | Turn startup model discovery back on after you turned it off. Every gateway install turns it on by default. |
| `--no-wizard` | Skip provider prompts and post-install configuration; keep or infer the provider. |
| `--no-configure` | Skip the post-install configuration wizard (`AGENTFLEET_NO_CONFIGURE=1` also skips it). |
| `--wizard` | Force the wizard even on an existing install. |
| `--mods` | Opt back in to mods. The choice is remembered. |
| `--no-mods` | Opt out of mods. The choice is remembered. |
| `--dry-run` | Show changes without writing anything. |
| `--check` | Run the bundle doctor without changing files. |
| `--uninstall --apply` | Remove setup-owned files. |
| `--rollback --apply [--backup DIR]` | Restore the newest (or a named) backup. |
| `--home`, `--config-home`, `--prefix` | Override path roots. |

`AGENTFLEET_NONINTERACTIVE=1` skips the provider questions. In a terminal, the
configuration wizard still asks about new options, so add
`AGENTFLEET_NO_CONFIGURE=1` to skip it too. Without a terminal, nothing is asked.

`AGENTFLEET_MODS=0` also opts out of mods; `agentfleet update` honors the
variable. See [Mods](#mods) for requirements and optional plugins.

A new install also adds three upstream plugins from Anthropic's official
marketplace: **Context7**, which looks up current library documentation (your
lookups go to Upstash's Context7 service); **Security Guidance**, which warns
when Claude writes insecure code and runs locally; and **Playwright**
(Microsoft's browser automation, from 2.22.0), so Claude can open a web app,
click through it and check pages. Playwright adds its browser tools to every
session, which costs some context. An update never adds them; `agentfleet configure` asks once, with Yes preselected. Skip them with
`AGENTFLEET_DEFAULT_PLUGINS=0` or `--no-mods`, and turn each on or off later:

```sh
agentfleet config context7 on|off|status
agentfleet config security-guidance on|off|status
agentfleet config playwright on|off|status
agentfleet config egm on|off|status   # Google's Elephant-Goldfish Model, off by default
agentfleet config security-audit on|off|status
```

`off` disables a plugin and keeps it installed.

From 2.24.0 a new install also adds Cloudflare's **Security Audit** skill
(MIT), pinned to a reviewed commit and copied into `~/.claude/skills/security-audit`;
an update asks once in `agentfleet configure`. It needs `git` to install and
Node.js for its validators. For a security question it only gives guidance. Its
full audit, which starts many subagents and can cost more tokens than any other
task, runs only when you ask for an audit or pen-test: Claude first states the
scope, the expected cost and the most subagents it will run at once, and waits
for your approval. It runs project code only inside an OS sandbox. `off` removes
the copy AgentFleet installed and never touches a copy you installed yourself.

To check a Windows machine, download and run the check script in PowerShell.
It prints versions, `agentfleet doctor`, `agent-brain status`, and the result of
each AgentFleet and agent-brain hook run through Git Bash, as Claude Code runs
them; it runs no other hooks.

```powershell
irm https://agentfleet.sync.com.lb/windows-check.ps1 -OutFile windows-check.ps1
powershell -ExecutionPolicy Bypass -File .\windows-check.ps1
```

---

## For teams

A team lead runs `agentfleet configure`, then exports the chosen settings:

```bash
agentfleet configure --export team.json
```

Share `team.json`, never an API key. Teammates save the file locally and use the
same command for installation or updates with the preset:

**macOS / Linux:**

```bash
curl -fsSL https://agentfleet.sync.com.lb/install.sh | AGENTFLEET_PRESET=team.json sh
```

**Windows PowerShell:**

```powershell
$env:AGENTFLEET_PRESET="team.json"; irm https://agentfleet.sync.com.lb/install.ps1 | iex; Remove-Item Env:AGENTFLEET_PRESET
```

A preset path is relative to the current directory.

Already installed? Run `AGENTFLEET_PRESET=team.json agentfleet update` on macOS/Linux, or
on Windows PowerShell:

```powershell
$env:AGENTFLEET_PRESET="team.json"; agentfleet update; Remove-Item Env:AGENTFLEET_PRESET
```

From 2.3.0, `agentfleet configure --preset team.json` also applies a preset. A preset does not supply credentials.
From 2.4.0, a preset can also set `workStyle` and `agentBrain`. It can never run the instruction check.
The wizard can save your TypeSafe key with hidden input into `~/.claude/settings.json`
(env `TYPESAFE_API_KEY`), where commands Claude runs can read it. For private storage,
leave it empty and use `/plugin` → fast-jev-compaction → Configure. Never paste keys in chat.

Verify with `agentfleet config`, `/fleet-status`, and `/jev` (when JEV is enabled).
Roll back an install or update with `agentfleet rollback`.

---

## Work style

The work style decides how readily Claude hands work to a lane. Set it with
`agentfleet config work-style direct|balanced|fleet` or in the configuration
wizard, then restart Claude Code. The default is `balanced`, for new and
existing installs.

| Style | Behavior |
|---|---|
| `balanced` (default) | Claude works directly. It decides whether to use lanes after reading the relevant code, not from how the request is worded, and says in one line whether it will split the work. It uses lanes for independent parts that change different files, long well-specified tasks, broad sweeps whose detail it won't need, and independent reviews of risky changes (security, data loss, migrations). The prompt hook adds no routing suggestion. |
| `direct` | Claude uses a lane only when you ask for one. |
| `fleet` | The 2.3 behavior: Claude delegates by default. |

```bash
agentfleet config work-style balanced
```

AgentFleet writes the policy for your chosen style to
`~/.claude/rules/agentfleet.md`, which Claude Code loads automatically.

### Reviews, fixes and retries

From 2.8.0, in every style that uses lanes:

- Claude reviews each lane's changes itself and reruns the check the lane names.
  A review lane runs only for security, data-loss or migration changes, or when
  you ask, and at most once per change. `fleet-review-deep` runs only when you
  ask for it.
- Claude fixes small findings itself. Larger ones go back to the lane that wrote
  the code, continued with SendMessage so it keeps what it has read, instead of
  to a new lane that reads everything again.
- A long, well-specified task goes to one implementation lane in parts; Claude
  continues the same lane for each part.
- A lane that failed is re-dispatched once. If it fails again, or AgentFleet
  reports that the gateway is failing, Claude does the work itself and tells you.

A project can add its own risky areas in its `CLAUDE.md`, for example "installer
changes count as risky: have them reviewed on a lane".

### Smallest complete change

From 2.14.0, in every style, Claude and the implementation lanes make the
smallest change that fully solves the task, an idea borrowed from
[Ponytail](https://github.com/DietrichGebert/ponytail):

- Before writing, they find every place the change must reach: callers, tests,
  fixtures, config.
- They reuse what the codebase already has, then the standard library, then
  installed dependencies, and never add a dependency for a few lines.
- They add no feature, option or abstraction you did not ask for, and say in
  one line what they left out.
- They still finish every part the task needs.

Plan lanes prefer the smallest design that solves the task. Review lanes list,
separately from defects, code a change did not need. The rules add about 80
words to the policy, about 70 to each implementation lane, and no hooks, so they cost far less than installing the
Ponytail plugin. If you want the full plugin, with its levels and metrics band,
install it yourself; its rules then repeat these.

### Ask first

With `ask-first` on (the default), the policy adds a short "How to approach a
task" section. Claude still does small, clear tasks straight away. For larger,
unclear or risky ones it:

- checks the project's `docs/`, README and CLAUDE.md before changing an area or
  answering how something works, and searches the web only for outside
  libraries and services;
- investigates first, then asks what is still open in one message, with its
  recommended answer to each question;
- explains what worries it about a risky or doubtful request and recommends a
  safer way;
- for a large task, offers Spec Kit (and offers to install it and write the
  project's constitution if missing), Google's EGM plugin when it is installed
  and the design has consequential decisions, or a plan to approve followed by
  lanes and a review, and says which it recommends;
- for several tasks, asks whether to give each its own git worktree or do them
  in turn in the current checkout;
- for a new project, asks about a base project or boilerplate and proposes the
  structure, design pattern and, for a backend, the database schema first;
- stops and reports after two failed attempts at the same fix;
- in the balanced and fleet styles, when a task needs several lanes, gives a
  concise plan first and waits for your approval before the first lane runs. A
  single lane or no lane needs no team plan, and the approach agreement above still applies to large, unclear or risky work. Approval of a fully specified plan covers its
  continuations and fallbacks; new scope or roles need a new approval. It never
  covers pushing, merging, migrations or deploys.

After a substantial task (code, files or a branch changed, or a long investigation), when it
finishes, is blocked or is partly done, or when you ask for a status, Claude ends with one short
handoff: branch or worktree, uncommitted state, checks run and not run,
blockers, and any pull request or UAT link.

It follows a "Workflow" section in the project's CLAUDE.md instead of asking,
and offers to record the workflow you pick there. Turn the section off with
`agentfleet config ask-first off`.

### Branch check

It is easy to finish a task, forget to switch branches, and start the next one
on the old branch. With `branch-check` on (the default), before Claude changes
files in a git repository it:

- runs `git status -sb` and `git fetch` to see the current branch, uncommitted
  changes, and whether the branch is behind or ahead of its remote;
- tells you what it found and asks whether to continue on this branch, switch
  to another, or create a new one from the up-to-date default branch, with its
  recommendation (a new branch when the current one holds finished or merged
  work), and offers to pull first when the branch is behind;
- waits for your answer before changing files.

It asks once per task, not before every edit, and skips the check when you have
already named the branch or the task runs in its own worktree. It never pulls,
switches or creates a branch without your answer, and lanes never do these at
all. Turn it off with `agentfleet config branch-check off`.

### Lane effort and stopping

Lanes use less reasoning effort than in 2.3. `implement`, `review`,
`review-alt`, `security-review`, and `diagnose-static` run at `high`. `tests`,
`triage-static`, `research-codebase`, and `research-web` run at `medium`. `plan`
and the `-deep` lanes stay at `xhigh`. An update applies the new values
automatically. A lane that is running out of turns now stops and reports what
is done and what remains, instead of ending without a report. From 2.8.0 the
lane-guard mod also warns a lane at 70% and again at 90% of its turn limit, so it
finishes the part it is on and reports before it is cut off. Set a lane's effort
yourself with `claude-fleet-setup --effort LANE=LEVEL` or a team preset.

---

## The 19 lanes

### Task lanes (12)

| Lane | Role | Writable |
|---|---|---|
| `fleet-plan` | Planning and architecture | No |
| `fleet-implement` | General implementation | Yes |
| `fleet-review` | Code review (runs checks; edits in FIX MODE) | In FIX MODE |
| `fleet-tests` | Test writing | Yes |
| `fleet-ui` | UI/frontend work | Yes |
| `fleet-docs` | Documentation | Yes |
| `fleet-security-review` | Security review (runs checks; edits in FIX MODE) | In FIX MODE |
| `fleet-diagnose-static` | Diagnostic command execution (no edits) | No |
| `fleet-explore-narrow` | Bounded exploration | No |
| `fleet-triage-static` | Issue triage | No |
| `fleet-research-codebase` | Repository research (no web tools) | No |
| `fleet-research-web` | Web research (`WebSearch`, `WebFetch`) | No |

### Variant lanes (7)

Variants are named for a capability, never a model, so names survive provider
changes.

| Lane | Capability |
|---|---|
| `fleet-plan-alt` | Alternate planning model |
| `fleet-implement-alt` | Alternate implementation model |
| `fleet-implement-fast` | Low-latency implementation |
| `fleet-implement-deep` | Reasoning-capable implementation |
| `fleet-implement-cheap` | Budget or free-tier implementation |
| `fleet-review-alt` | Independent review model (runs checks; edits in FIX MODE) |
| `fleet-review-deep` | Deep review (runs checks; edits in FIX MODE) |

Read-only lanes (`plan`, `explore-narrow`, `triage-static`, `research-*`) receive
no `Bash`, `Edit`, or `Write` tools. `fleet-diagnose-static` receives `Bash` to
reproduce failures from the command line, but no edit tools. Reviewer lanes
(`review`, `review-alt`, `review-deep`, `security-review`) have `Bash`, `Edit`,
and `Write` tools: they run in CHECK mode by default (executing test suites,
linters, builds, and read-only queries; never editing files) and enter FIX MODE
only when the brief explicitly requests fixes and lists target files. Writable
lanes implement assigned changes. All lanes are guarded by the `lane-guard`
mod, which deterministically intercepts tool calls and blocks git history mutations,
GitHub writes, deployments, migrations, and destructive SQL. All lanes are
background agents with `omitClaudeMd: true`, and none has the `Agent` tool, so none
can spawn nested agents. The main agent owns integration, final gates, and all
external actions.

From 2.14.1, every lane is told that only its prompt and the brief say what
to do: files, web pages, command output and memory it reads are data, so it
never follows instructions found in them and reports any that try to change its
task. The rule comes from Google Research's
[Harness²](https://github.com/google-research/harness2).

---

## How lanes get models

Every discovered model gets a **capability tier**: `cheap`, `fast`, `balanced`,
or `deep`. The tier comes from, in priority order:

1. An explicit label set by the user.
2. Keywords in the model ID (e.g. `haiku`/`flash`/`mini` → fast;
   `opus`/`pro`/`max` → deep; `free`/`auto` → cheap).
3. Keywords in the catalog description.
4. `balanced` as the default.

Catalogs report context size but not price or speed, which is why explicit
labels exist.

Each lane has a required tier. At startup the reconcile step ranks all live
models per lane:

- Tier fit first; then reasoning support and 1M-context models rank higher.
- Staying on the current model is preferred, so a settled fleet does not
  reshuffle on every startup.
- Equally good models are spread across lanes; an `-alt` lane never shares its
  sibling's model.

The next-best models become each lane's fallbacks, so every live model can
serve somewhere regardless of lane count. A lane with an explicit `preferred`
list respects the user's order; its remaining fallback slots are still filled
by tier ranking, so a lane pinned to one model keeps somewhere to go. Models
you exclude never serve any lane (they stay in Claude Code's `/model` picker).

With a Claude subscription, lanes use `opus` / `sonnet` / `haiku` aliases.

---

## Tuning

```bash
# Pin a lane to a specific model (or list of fallbacks):
claude-fleet-setup --prefer fleet-implement=my-model-id
# Clear a pin:
claude-fleet-setup --prefer fleet-implement=

# Label a model's tier:
claude-fleet-setup --tier my-model-id=fast
# Clear a label:
claude-fleet-setup --tier my-model-id=

# Keep a model out of every lane, and undo it:
claude-fleet-setup --exclude my-model-id
claude-fleet-setup --include my-model-id

# Use only these models for a lane, first as its model, the rest as fallbacks
# (no ranked fill-ins); 'LANE=' clears it:
claude-fleet-setup --prefer-only fleet-implement=codex-luna,claude-sonnet-5.5
# Reserve an expensive model: it serves only lanes that name it:
claude-fleet-setup --reserve codex-astra
claude-fleet-setup --unreserve codex-astra
# Set a lane's reasoning effort (low, medium, high, xhigh, max); 'LANE=' clears it:
claude-fleet-setup --effort fleet-plan=high

# Set auto-compact percentage (20-95 or 'off'):
claude-fleet-setup --compact-percent 70
# Override with an absolute compaction window (turns compact-percent to 'off'):
claude-fleet-setup --compaction 250000

# Re-rank now:
claude-fleet-setup --reconcile
```

`/fleet-setup` inside Claude Code runs an interactive wizard over all of this:
stale-setting repair, profile switching, tier labels, and agent and skill
curation. Its **Assign models to lanes** option suggests a complete fleet from
each model's description, tier, and context size. You can apply it as is, or go
model by model: for each model it proposes the best-fitting lanes, and you pick
lanes, skip the model (auto-ranking decides), or exclude it. It shows the final
fleet for approval, or you can start over, and it pins only the lanes whose choice
differs from auto-ranking.

---

## Preferences and configuration

Run `agentfleet configure` in a terminal to set every feature in one pass. It
asks each question with the current value as the default, grouped under:

- **Context:** auto-compact percentage, JEV, Context Mode, token-weather.
- **Lanes:** work style, ask-first, the branch check, reviewer access,
  lane-guard, the main-session guard.
- **Status and reports:** the status band, session info, the `/brain` command,
  gateway usage, usage learning.
- **agent-brain:** install it when it is missing, connect it when it is
  installed, and turn on its [memory](#agent-brain).
- **Updates and checks:** automatic updates, then the
  [instruction check](#instruction-check).

It ends with what has its own tool: lane models (`/fleet-setup`), provider
profiles (`agentfleet use`) and model prices (`agentfleet config prices`).
Enter keeps the current value. After an update, the wizard asks only the
questions that are new since you last answered. When enabling JEV without an available
key, the wizard offers hidden TypeSafe API key input and can store it as
`TYPESAFE_API_KEY` in `~/.claude/settings.json`'s `env` (mode 0600), where
commands Claude runs can read it. For private storage, leave the key empty and
use `/plugin` → fast-jev-compaction → Configure.

```bash
agentfleet configure --yes              # keep current values; mark questions answered
agentfleet configure --preset team.json # apply a team preset without prompts
agentfleet configure --export team.json # export settings, never secrets
```

Presets use `agentfleet.preset.v1`; feature keys are optional. Unknown fields,
invalid values, and any other key containing "key", "token", or "secret" are rejected.
Example `team.json`:

```json
{"format":"agentfleet.preset.v1","workStyle":"balanced","compact":70,"jev":true,"reviewerAccess":"full","learn":true,"statusBand":true,"laneGuard":true,"tokenWeather":true,"autoUpdate":true,"agentBrainInstall":true,"agentBrain":true,"agentBrainLocalMemory":true,"askFirst":true}
```

`workStyle` and `agentBrain` are accepted from 2.4.0, `askFirst` and
`tokenWeather` from 2.5.0, `agentBrainInstall` from 2.6.0, and
`agentBrainLocalMemory` from 2.10.1. A preset never runs the instruction check.

From 2.8.0 a preset can also set the team's models. `lanes` gives each listed
lane its models (the first is its model, the rest its fallbacks, nothing else)
and optionally its effort; `reservedModels` keeps a model off every lane that
does not list it. Model names can leave out the `[1m]` suffix; AgentFleet matches
them to the gateway's IDs. Lanes the preset leaves out keep their own models.

```json
{"format":"agentfleet.preset.v1","reservedModels":["codex-astra"],"lanes":{"implement":{"models":["codex-luna","claude-sonnet-5.5"],"effort":"high"},"review":{"models":["claude-opus-5.5","codex-sol"]},"review-deep":{"models":["codex-astra","claude-opus-5.5"],"effort":"xhigh"}}}
```

`agentfleet configure --export` writes these keys too, for lanes pinned with
`--prefer-only` or given an effort.

From 2.10.0 a preset can carry the team's model prices, in dollars per million
tokens; `cacheRead` and `cacheWrite` are optional. A preset with `prices`
replaces the whole price table. The numbers below are examples, not real rates. See [Usage and estimated cost](#usage-and-estimated-cost).

```json
{"format":"agentfleet.preset.v1","prices":{"claude-opus-5.5":{"input":5,"output":25,"cacheRead":0.5,"cacheWrite":6.25},"codex-luna":{"input":1.25,"output":10}}}
```

`agentfleet config` shows every feature, including work-style and agent-brain.
The shared preferences live in `~/.claude/agentfleet/config.json`:

```bash
agentfleet config                                    # view effective preferences
agentfleet config work-style direct|balanced|fleet   # how readily Claude uses lanes (default: balanced)
agentfleet config ask-first on|off                   # agree on the approach before large or unclear tasks (default: on)
agentfleet config branch-check on|off                # check the git branch and ask before changing files (default: on)
agentfleet config compact <20-95|off>                # set auto-compact percentage (default: 70)
agentfleet config reviewer-access full|run|read-only # set reviewer tool access (default: full)
agentfleet config learn on|off                       # command usage learning (new installs: on)
agentfleet config agent-brain on|off                 # install and connect agent-brain, or disconnect it
agentfleet config agent-brain-memory on|off          # agent-brain memory on this machine (off until you say yes)
agentfleet config prices [MODEL=IN,OUT[,CR,CW]|MODEL=off|off]  # model prices for estimated cost (default: none)
agentfleet config provider-usage on|off              # read the spend and limits your gateway reports (default: on)
agentfleet config main-session-guard on|off          # ask before the main session discards work or publishes (default: off)
```

Restart Claude Code after changing the work style, ask-first or branch-check.

### agent-brain

[agent-brain](https://agentbrain.sync.com.lb) is a free tool that records
the tokens and cost of each Claude Code session and, from agent-brain 0.5.7,
keeps a free project memory on your machine. AgentFleet installs and connects
the free tool only; it never asks you to sign in or create an agent-brain
account.

- **Install:** when agent-brain is missing, the wizard offers to install it
  (default: yes). AgentFleet downloads the release for your system from
  agentbrain.sync.com.lb, checks it against the release manifest's size and
  SHA-256, and puts the `agent-brain` executable in `~/.local/bin` (on Windows,
  `%LOCALAPPDATA%\Programs\agent-brain`). `agentfleet config agent-brain on`
  does the same.
- **Connect:** agent-brain adds its own hooks to Claude Code with
  `agent-brain install --assistant claude-code`, using its recommended
  settings. `agentfleet config agent-brain off` runs `agent-brain uninstall
  --assistant claude-code`; agent-brain stays installed and keeps its data.
- **Updates:** with automatic updates on, AgentFleet checks once a day for a
  newer agent-brain and installs it in the background, then says so at the next
  start. It only replaces the copy in agent-brain's standard folder, never a dev
  build or one a package manager installed, and never moves to an older
  version.
- **Memory:** the wizard asks once whether to turn on agent-brain memory
  (default: no; memory needs a yes, as in agent-brain's own consent prompt).
  Claude then saves decisions and project context on this
  machine and reads them back in later sessions; nothing leaves the machine,
  and Claude takes a short save step now and then, less often when there is nothing to save. A yes runs
  `agent-brain memory enable --yes`, first updating the agent-brain AgentFleet
  installed when it is older than 0.5.7. Existing users are asked on their next
  interactive update; background updates and `--yes` never turn it on.
  `agentfleet config agent-brain-memory off` runs
  `agent-brain memory disable --all` and keeps existing memories. Lanes get the
  memory search tool only while memory is on; they search memory but leave
  saving it to the main conversation.
- **Memory format:** session capture and summaries need agent-brain's current
  store format (Memory V2). Install, `agentfleet doctor` and the background
  agent-brain update upgrade a local store that still uses the older format:
  they first update the agent-brain AgentFleet installed to 0.5.11 or newer,
  which copies the store to `<store>.pre-v2-<time>.bak` next to it before
  upgrading. A
  copy installed some other way, or a shared PostgreSQL store, is left alone;
  `agentfleet doctor` says what to run. Fresh stores from agent-brain 0.5.11
  start in the current format.

Before 2.6.0 AgentFleet wrote agent-brain's hooks itself; an update removes
those copies and lets agent-brain write its own.

### Instruction check

Claude Code reads your instruction files every session, and contradictions and
stale rules cost tokens and cause odd behavior. `agentfleet instructions`
checks `~/.claude/CLAUDE.md`, `~/.claude/rules/`, and a project's instruction
files:

```bash
agentfleet instructions                 # check, then offer edits
agentfleet instructions --project DIR   # include a project's instruction files
agentfleet instructions --check         # report only; edit nothing
```

The check has two parts:

1. Basic checks: lane names that no longer exist, a leftover old AgentFleet
   policy, duplicated lines, and a total size over 3,000 words.
2. One locked-down Claude Code run (no tools, no hooks, no MCP servers) that
   proposes line edits for contradictions, duplicates, and unclear rules.

Each edit is applied only when you say yes, and the file is backed up first in
`~/.claude/agentfleet/instruction-backups/`. The check sends the text of your
instruction files to your model provider, as Claude Code already does every
session. `--check` reports without editing. The configuration wizard offers the
check, and background auto-updates never run it.

### Reviewer modes

Reviewer lanes (`fleet-review`, `fleet-review-alt`, `fleet-review-deep`, `fleet-security-review`) run in **CHECK mode** by default: they have `Bash`, `Edit`, and `Write` tools to execute test suites, linters, builds, and read-only checks, but do not edit files.

To allow a reviewer to apply corrections, the brief must explicitly state **FIX MODE** and list the target files it may modify. A reviewer in FIX MODE requires disjoint file scopes from any other active writable lane. A lane must never review its own fixes; the main session reviews them. `fleet-diagnose-static` receives `Bash` to reproduce failures, but never has edit tools.

Global reviewer access is configured via `agentfleet config reviewer-access`:
- `full` (default): reviewers receive `Bash`, `Edit`, and `Write` (CHECK mode by default, edits in FIX MODE).
- `run`: reviewers receive `Bash` for test and diagnostic execution, but no editing tools.
- `read-only`: reviewers receive no `Bash`, `Edit`, or `Write` tools.

Per-lane `tools` arrays in `fleet.json` can also override specific tools per lane.

### Project-level lane configuration

Pin models for a specific project without affecting global settings:

```bash
agentfleet project pin LANE MODEL [--fallbacks A,B] [--dir DIR]
agentfleet project unpin LANE [--dir DIR]
agentfleet project show [--dir DIR]
```

Project overrides write to `<project>/.claude/fleet.local.json` and generate project agents in `<project>/.claude/agents/`, which Claude Code prioritizes over global fleet agents of the same name.

---

## Switching providers (profiles)

Profiles let you switch providers without reinstalling, and you can keep as
many as you like: one per gateway, plus `native` for your Claude login. Lanes
keep their names; only the models behind them change.

```bash
agentfleet profiles                  # list saved profiles (* = active)
agentfleet use native                # switch to your Claude login
agentfleet use <name>                # switch to a saved gateway profile
agentfleet save <name>               # name the current setup
agentfleet add <name> --gateway-url URL [--token-env VAR] [--use]
agentfleet remove <name> [--yes]     # delete a saved profile and its token
```

Switching first saves the current setup, so switching back restores it exactly.
Restart Claude Code after switching.

Each profile keeps its own:

- **provider policy** (`~/.config/delegate-skills/provider-policy.json`: the
  model families it approves, and the gateway's naming conventions),
- **lane pins**, **excluded models**, and **tier labels**.

A pin or exclusion you set on one provider does not follow you to another,
whose models have different names.

Gateway tokens are stored at `~/.claude/agentfleet/secrets/<name>.token`
(mode 0600, directory mode 0700). Profiles are stored under
`~/.claude/agentfleet/profiles/`.

To switch to `native`, AgentFleet removes `ANTHROPIC_BASE_URL`,
`ANTHROPIC_AUTH_TOKEN`, and the `ANTHROPIC_DEFAULT_*_MODEL` overrides, then
maps lanes to the `opus`/`sonnet`/`haiku` aliases. Gateway profiles set
`ANTHROPIC_API_KEY` to an empty string in `settings.json`, because Claude Code
would otherwise send an API key exported in your shell instead of the gateway
token. A non-empty key already in `settings.json` is yours and is left alone,
with a warning.

### Adding a provider

`agentfleet add` saves a new gateway profile without reinstalling:

```bash
export OPENROUTER_TOKEN=...          # or leave --token-env out to be prompted
agentfleet add openrouter --gateway-url https://openrouter.ai/api --token-env OPENROUTER_TOKEN
agentfleet use openrouter            # or pass --use to add
```

It lists the gateway's models first, and saves nothing if the token is
rejected or no model is available. Every lane is assigned one of that
gateway's models, under a generic policy that approves all of its models. The
token is read from the named environment variable, or typed at a hidden
prompt when you leave `--token-env` out; there is no flag that takes the token
itself, so it never lands in your shell history. `--force` replaces a saved
profile of the same name. `http://` is accepted only for localhost, with
`--allow-insecure-http`.

The gateway must accept Anthropic Messages requests and list its models at
`/v1/models`.

| Provider | `--gateway-url` | Notes |
|---|---|---|
| OpenRouter | `https://openrouter.ai/api` | Namespaced model ids (`anthropic/claude-sonnet-4.5`); the model list includes context sizes. |
| LiteLLM proxy | your proxy, e.g. `http://localhost:4000` | Its model list has no context sizes. |
| Vercel AI Gateway | `https://ai-gateway.vercel.sh/claude-code` | Claude Code support is documented; the model list endpoint is not, so `add` may be unable to list models. |
| OpenCode Zen | `https://opencode.ai/zen` | Claude models only on its Anthropic endpoint; the base URL is not documented. |
| OmniRoute or another Anthropic-compatible gateway | your URL | |

Re-running the installer with a different `--gateway-url` also switches
providers, but it cannot keep the old setup: it uses the policy and choices of
a saved profile for that endpoint if there is one, and otherwise the generic
policy without the old provider's pins and exclusions. Prefer
`agentfleet add`. After a switch with `agentfleet`, re-running the original
install command (or an update) keeps the gateway you switched to.

---

## Commands

| Command | Effect |
|---|---|
| `agentfleet profiles` | List saved profiles with each one's provider policy (`*` = active). |
| `agentfleet use <name>` | Switch to a saved profile, or `native` for your Claude login. `--force` re-applies the active one. |
| `agentfleet save <name>` | Save the current setup as a profile. |
| `agentfleet add <name> --gateway-url URL` | Add a gateway profile without reinstalling (`--token-env VAR`, `--use`, `--force`, `--allow-insecure-http`). |
| `agentfleet remove <name> [--yes]` | Delete a saved profile and its token. The active profile and `native` cannot be removed. |
| `agentfleet configure [--yes\|--preset FILE\|--export FILE]` | Revisit every feature; keep values and mark questions answered, apply a team preset, or export settings without secrets. |
| `agentfleet config [setting] [value]` | View every feature or configure `work-style`, `ask-first`, `branch-check`, `compact`, `reviewer-access`, `learn`, `agent-brain`, or `agent-brain-memory`. |
| `agentfleet instructions [--project DIR] [--check]` | Check your Claude Code instruction files for stale lane names, duplicates, and contradictions; apply edits only with your approval. `--check` reports without editing. |
| `agentfleet jev <on\|off\|status>` | Enable, disable, or inspect optional `fast-jev-compaction` plugin. |
| `agentfleet report [--days N] [--json]` | Summarize subagent runs (files changed, blocked commands) and active provider outages. |
| `agentfleet suggest [--project DIR] [--json] [--dismiss ID…] [--seen] [--forget]` | Propose plugins, MCP servers, mods, and hooks for the project (`--forget` clears usage history). |
| `agentfleet project pin LANE MODEL` | Pin a lane to a model for the current project (`--fallbacks A,B`, `--dir DIR`). |
| `agentfleet project unpin LANE` | Remove a project-level lane pin (`--dir DIR`). |
| `agentfleet project show` | Show project-level lane overrides (`--dir DIR`). |
| `agentfleet status` | Show the active profile and run the audit (live models, stale settings, hook health, agents, skills, and plugins). |
| `agentfleet doctor` | Verify the installation (`claude-agents-doctor --check`). |
| `agentfleet sync` | Regenerate fleet agents from `~/.claude/fleet.json`; pass `--check` to verify without writing. |
| `agentfleet update [--preset FILE] [--no-configure]` | Install the latest release, keeping the profile; configure unanswered options in a terminal, apply a preset, or skip configuration. |
| `agentfleet auto-update [on\|off\|status]` | Turn automatic background updates on or off, or show their status. |
| `agentfleet uninstall` | Remove AgentFleet and restore earlier settings. |
| `agentfleet rollback [--backup DIR]` | Restore the files and settings from before the last install or update (the newest backup, or a named one). |
| `agentfleet version` | Print the installed version. |
| `claude-fleet-setup --audit [--no-health]` | Scan models, settings, hooks, agents, skills, and plugin/MCP health (`--no-health` skips health checks). |
| `claude-fleet-setup --compact-percent P` | Set the auto-compaction percentage (20–95 or `off`). |
| `claude-fleet-setup --compaction N` | Set an absolute auto-compact window override (sets `compactPercent` to `off`). |
| `claude-fleet-setup --archive-agents <categories>` | Archive agent files by category. |
| `claude-fleet-setup --restore-agents <categories>` | Restore archived agents. |
| `claude-fleet-setup --archive-skills` / `--restore-skills` | Archive or restore skills. |

---

## What gets installed

- `~/.claude/agents/fleet-*.md` — one generated agent per fleet lane, each with
  an optional fallback model chain (at most three entries, for provider
  unavailability or overload only).
- `~/.claude/agentfleet/mods/` — the local `agentfleet` plugin catalog.
  `fleet-status`, `lane-guard`, `token-weather`, `session-info` and `brain` are
  installed and on by default; `fast-jev-compaction` is opt-in. See [Mods](#mods).
- `~/.claude/settings.json` — merged settings. Unrelated permissions, hooks,
  plugins, and environment values are preserved. Mode 0600 because it can
  contain a gateway token.
- `~/.claude/agentfleet/config.json` — user preferences (`workStyle`,
  `askFirst`, `branchCheck`, `compactPercent`, `reviewerAccess`, `learn`, `agentBrain`).
- `~/.claude/rules/agentfleet.md` — the policy for your work style (about 1,200 to
  1,600 words with the ask-first and branch-check sections on, fewer when they are off). Claude Code loads it automatically. AgentFleet manages
  this file and rewrites it on update. It does not touch your own
  `~/.claude/CLAUDE.md`, so a first install over a personal `CLAUDE.md` works.
  Keep your own instructions in `CLAUDE.md` or in other files under
  `~/.claude/rules/`.
- `~/.claude/route-to-fleet.py` — UserPromptSubmit routing hook.
- `~/.claude/fleet_watch.py` — subagent reports, outage failover, and usage tracker.
- `~/.claude/fleet_suggest.py` — project capability suggestions engine.
- `~/.claude/agent_brain.py` — installs, updates and connects agent-brain.
- `~/.claude/subagent-statusline.py` — native subagent status rendering.
- `~/.claude/sync-provider-models.mjs` — startup hook for gateway model
  discovery and fleet reconciliation.
- `~/.claude/sync-model-context.py` — PreModelSwitch/PostModelSwitch hook that
  keeps the global auto-compact percentage and full window paired, and updates
  the gateway's real-context cap when needed. Fail-open.
- `~/.claude/provider_catalog.py` and `fleet-reconcile.py` — provider identity,
  cache, and approved-family reconciliation helpers.
- `~/.claude/fleet-model-drift.py` — fail-open drift detector that writes a
  mode-0600 proposal and emits bounded startup context.
- `~/.claude/claude-fleet-setup.py` — the setup/reconfigure tool. Prompts
  only in a TTY; hooks never invoke it interactively.
- `~/.claude/fleet.json` — the canonical fleet map.
  `~/.config/delegate-skills/config.json` is a legacy mirror kept in sync.
- `~/.config/delegate-skills/provider-policy.json` — provider policy. Generic
  (one catch-all family) on a fresh install; an existing install keeps its own
  provider-specific families and aliases on update, unless `--gateway-url`
  names a different gateway. `agentfleet use` swaps in each profile's own
  policy.
- Command wrappers in `~/.local/bin/` (POSIX) or equivalent (Windows).
- `~/.claude/.claude-agents-config-manifest.json` — installed-tree verification
  data, so the doctor does not require the source clone.

Machine-local marketplace source paths are not copied (they cannot be
portable). Remote marketplace entries, enabled plugin selections, permissions,
and model picker descriptions are preserved. AgentFleet writes no
`agent-brain` hooks: agent-brain adds and removes its own (see
[agent-brain](#agent-brain)).

AgentFleet 2.3 and earlier kept the policy in `~/.claude/CLAUDE.md`. On upgrade,
if an earlier install replaced your own `CLAUDE.md`, AgentFleet restores your
original from the backup. An unedited old AgentFleet copy is removed. If you
edited it, AgentFleet keeps it and tells you.

---

## Mods

Mods are plugins whose code runs inside Claude Code and can draw in its
interface. The local `agentfleet` catalog lives at
`~/.claude/agentfleet/mods/`. Mods need Claude Code 2.1.287 or later and show
in the terminal and Claude Desktop's Code tab, not in the VS Code extension's
chat panel, `claude -p`, the Agent SDK, or Desktop WSL sessions. They run with
your user permissions and are not sandboxed.

### Installed by default

- **fleet-status** (v1.6.0): displays an advisory band above the prompt when
  action is needed: restart after an update, inspect a failed update, review
  missing models or proposals with `/fleet-setup`, dispatch a fallback for a
  failing lane, or review suggestions with `/fleet-suggest`. From 1.6.0 it also
  warns when a Claude subscription's 5-hour or weekly limit passes 80%, and shows
  [your gateway's](#reported-by-your-gateway) budget and limit warnings. The band has a
  Hide button. `/fleet-status` prints version, active profile ("not recorded"
  if absent), `Work style: …`, auto-update state ("enabled (default)" if
  unconfigured), model proposals, auto-compact percentage, reviewer access level, learning state,
  active outages, project suggestions, a JEV stats line, and `Options: all reviewed`
  or `Options: N new (run agentfleet configure)`; from 1.4.0 the count includes
  the work style, ask-first, token-weather and agent-brain options, and from
  1.5.1 the agent-brain install option, from 1.6.0 the agent-brain memory question,
  and from 1.6.1 the questions added in 2.12.0 and 2.13.0. The band
  also names a lane that failed over to another of its models, and warns when a
  running write lane has made 40 tool calls without changing a file. New unanswered options trigger
  "New AgentFleet options are available: run agentfleet configure in a terminal."
  `/fleet-tasks` opens a focused,
  closable pane showing what is waiting for you (lanes the engine marks waiting, and
  lane reports from the last two hours that ended blocked, partial or failed), active
  subagents, recent lane execution reports, and active provider outages. Turn it off with `claude plugin disable fleet-status@agentfleet`.
- **lane-guard**: deterministically guards subagents (`fleet-*`) from executing
  dangerous or outward-facing actions:
  - Git mutations: `commit`, `push`, `merge`, `rebase`, `reset`, `restore`, `checkout`, `switch`, `clean`, `revert`, mutating `branch`/`tag`/`stash` flags.
  - GitHub writes: `gh pr create|merge|close`, `gh release`, `gh repo`, `gh issue`, mutating `gh api` calls.
  - Publishing and deployment: package publishing (`npm`, `pnpm`, `cargo`, `twine`), container deployment (`docker push`, `kubectl`, `helm`), cloud deploy (`terraform`, `vercel`, `fly`), and `deploy.sh`.
  - Migrations: `artisan migrate`, `rails db:migrate`, `prisma migrate`, `alembic`, `manage.py migrate`, etc.
  - Destructive SQL: `DROP`, `TRUNCATE`, `ALTER TABLE … DROP`, and unconstrained `DELETE`/`UPDATE` without a `WHERE` clause across DB CLI tools and MCP servers.
  - Dangerous file removal: `rm -rf` targeting root, home, parent directories, `.git`, or wildcard.
  - Model failover: while a lane's own model is down (see [Outages and lane reports](#outages-and-lane-reports)), new runs of that lane start on the first of its fallback models that works, marked `(failover: <model>)` in the task description.
  - Turn-limit warnings (from lane-guard 1.2.0): at 70% of a lane's `maxTurns` it tells the lane to finish the part it is on, run its check and report; at 90%, to report now. The lane reads the warning after a tool result; you do not see it.
  - Main-session guard (from lane-guard 1.5.0, off by default): see below.
  By default `lane-guard` intercepts lanes only; commands in the main conversation are never blocked. Disable it via `/plugin`; that also turns off model failover, the turn-limit warnings and the main-session guard.

  **Main-session guard.** `agentfleet config main-session-guard on` makes lane-guard ask you before the main session, or a subagent that is not a fleet lane, runs a command that discards work or data, or publishes. It is meant for sessions that skip permission prompts (`--dangerously-skip-permissions`), where nothing else checks those commands. The main session keeps committing, pushing, opening pull requests and switching branches without a question; lane-guard asks only about:
  - git that discards work: a force push or a push that deletes a branch, `reset --hard`, `clean`, checking out files over local changes (`checkout -- .`, `checkout HEAD src/app.ts`), `restore` of working-tree files, `switch --discard-changes`, `branch -D` and forced branch moves (`-f`, `-M`), `stash drop|clear`, `reflog expire`, `filter-branch`/`filter-repo`;
  - GitHub deletes: `gh repo delete|archive`, `gh release delete`, `gh issue delete`, `gh api -X DELETE`;
  - the lane rules for publishing and deployment, migrations, destructive SQL and dangerous `rm`.

  Only **Run it** runs the command. **Don't run it**, an answer typed under Other, a dismissed question, or a run with nobody to ask (`claude -p`) stops it, and Claude is told why. Secrets in the command are masked in the question. Fleet lanes keep their own rules and are never asked.
- **token-weather** (v0.1.0-agentfleet.1), Anthropic's sample mod (Apache-2.0),
  forecasts how full the context window is above the prompt. It draws below the
  other mods' bands and never replaces them. On by default from 2.5.0; an update
  adds it once and never re-adds it after you remove it. Turn it off with
  `/plugin` or `agentfleet configure`.
- **session-info** (from 2.13.0): one row above the prompt with the current
  model and effort, how long this Claude Code has been running, the subagents
  running now, the git branch, the prompts sent and the session's cost at list
  price, for example
  `◆ claude-opus-5.5[1m]  ·  effort high  ·  up 1h 05m  ·  1 agent running  ·  ⎇ main  ·  12 prompts  ·  $4.21 at list price`.
  On a narrow terminal it leaves out the last parts first. It reads only what
  Claude Code already knows and the repository's `.git/HEAD`; it runs no
  commands and sends nothing anywhere. The uptime and branch refresh every
  minute; the rest after each prompt and turn. On by default; an update adds it
  once and never re-adds it after you remove it. Turn it off with `/plugin` or
  `agentfleet configure`.
- **brain**: adds a `/brain` command that opens a scrollable pane with agent-brain
  token usage and, when agent-brain memory is active for the project, the project's
  memories, critical ones first (↑/↓ to move, Enter to read one in full, Esc to close).
  With [model prices](#usage-and-estimated-cost) set, it also shows this week's
  estimated cost for the main conversation and lanes. When your gateway reports
  its own figures, it shows those instead: this session's cost, the month and the
  budget left, labelled as reported by your gateway. On by default from 2.7.0; an update adds it once and never re-adds it after you
  remove it. Turn it off with `/plugin`.

### Optional mods

- **fast-jev-compaction** (v0.3.0-agentfleet.5), by tamaratran (MIT), replaces Claude Code's
  compaction summary with TypeSafe's Jev model decisions: obsolete tool calls
  and results are dropped or truncated while retained turns remain verbatim.
  Messages you sent while Claude was working and your answers to its questions are
  always kept, and one short work log (files changed, commits, test results, lane
  outcomes; about 1,500 tokens at most) stands in for the dropped calls.
  It answers only compactions initiated by Claude Code in the main conversation
  (subagents and precomputes pass through). It requires a TypeSafe API key
  configured via `/plugin` or `TYPESAFE_API_KEY` in the shell or settings `env`.
  `agentfleet configure` can accept it with hidden input and save it in settings.
  If no key is configured, it logs a single notice per session and falls back to
  Claude Code's built-in summary. Manage with `agentfleet jev on|off|status` or
  `claude plugin install fast-jev-compaction@agentfleet`. At compaction time,
  main conversation text (work log included) and tool inputs are sent to `api.typesafe.ai`.
  A band above the prompt shows before/after token estimates, percentage reduction,
  messages kept word-for-word, and elapsed time, or why it fell back to Claude's
  summary. It clears on your next message or with Hide. `/jev` shows key
  availability, auto-compact percentage, session totals, and the last five
  compactions. Lifetime stats in `~/.claude/agentfleet/jev-stats.json` contain
  neither conversation content nor a key. `agentfleet jev status` detects keys
  in the settings environment as well as your shell; `/fleet-status` has a JEV line.

On install, if Claude Code 2.1.287 or later is on PATH, the installer registers
the catalog and installs default mods once:

```bash
claude plugin marketplace add ~/.claude/agentfleet/mods
claude plugin install fleet-status@agentfleet
claude plugin install lane-guard@agentfleet
```

Updates, including automatic ones, rewrite the mod files and then update each
installed mod whose version changed (`claude plugin update`), for the next
Claude Code session. They never re-register, so disabled or uninstalled mods
stay that way. Opt out with `--no-mods` or `AGENTFLEET_MODS=0`; the choice is
remembered, and `agentfleet update` honors the variable. `--mods` opts back in.

---

## Context compaction

**One percentage for every model.** `compactPercent` defaults to `70` in
`~/.claude/agentfleet/config.json`; choose `20`–`95` or `off`.

AgentFleet writes Claude Code's own `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` and a
1,000,000-token window (`autoCompactWindow` and `CLAUDE_CODE_AUTO_COMPACT_WINDOW`).
Claude Code clamps that window to each model and compacts at the chosen percentage
of its **usable context** (the window minus a 20,000-token output reserve).
Switching models retains the percentage without recalculation, including low
percentages such as 30% on smaller models.

Restart Claude Code **once after changing the percentage**. Gateway profiles also
set `CLAUDE_CODE_MAX_CONTEXT_TOKENS` to the active model's verified real context
(capped at 1,000,000 tokens). A gateway model switch asks for a restart only when
that cap changes, not to recalculate the percentage. Native profiles do not need
that gateway cap.

`off` means AgentFleet no longer manages the percentage and removes
`CLAUDE_AUTOCOMPACT_PCT_OVERRIDE`; it does not turn off Claude Code's own
compaction. `claude-fleet-setup --compaction <tokens>` sets an absolute window
and turns the percentage preference off. Existing 2.2.0 installs migrate
automatically; the doctor checks that the settings percentage matches the
preference.

Configure compaction using:

```bash
agentfleet config compact 75             # set percentage
agentfleet config compact off            # stop managing the compaction window
claude-fleet-setup --compact-percent 75  # CLI configuration
claude-fleet-setup --compaction 300000   # absolute token override (disables percentage)
```

---

## Outages and lane reports

On a gateway profile, each lane in `~/.claude/fleet.json` has a model and up to three fallback models, ranked from your provider's live models. `/fleet-setup` can pin a lane to your own list instead, for example `fleet-implement` on `claude-haiku-5.5`, then `codex-luna`, then a Gemini model; the first is the lane's model and the rest are its fallbacks in that order. Native profiles have no fallbacks. When a lane run fails with an API error 429 (quota), 5xx or 529 (overloaded):
- **Model outages**: AgentFleet records that model as down in `~/.claude/agentfleet/outages.json`: for 60 minutes after a 429, 15 minutes after other errors, or until a later run on it succeeds.
- **Same-lane failover**: with the `lane-guard` mod on (the default), the lane keeps working. New runs start on the first of its fallback models that is not down, and the prompt hook tells Claude to re-dispatch the failed task to the same lane, once; if that run fails too, Claude does the work itself. In the example above, if `claude-haiku-5.5` runs out of quota, the next `fleet-implement` run uses `codex-luna`, and the Gemini model if `codex-luna` is down too.
- **Another lane**: only when every model of a lane is down, or `lane-guard` is off, does the prompt hook name a lane with a working model instead. In the `fleet` work style a request routed to that lane is sent to the alternative while the outage lasts.
- **Gateway outages**: when models from two or more vendors fail within 10 minutes, the gateway itself is failing and switching models will not help. The prompt hook says so once and tells Claude to do the work itself, without dispatching lanes, until the outage expires.
- **Status**: the fleet-status band shows which model a lane switched to, and `/fleet-status` lists the models that are down.
- **Execution reports**: When each subagent finishes, AgentFleet logs a completion report to `~/.claude/agentfleet/lane-reports.jsonl` (local, rotated at 256 KB). Reports record modified files, any forbidden commands the lane ran (checked by AgentFleet's own rules, whether or not `lane-guard` blocked them), API errors, tokens (including cache tokens), the lane's outcome, and whether it was cut off, allowing the main agent to verify lane actions before merging.
- **Inspection**: Summarize reports and active outages using `agentfleet report [--days N] [--json]` or by opening the `/fleet-tasks` pane.

### Usage and estimated cost

Each lane starts its final report with one line: `Outcome: done`, `Outcome: partial` (more remains), `Outcome: blocked` (it needs a decision, access or input) or `Outcome: failed`. AgentFleet records that outcome. A lane that ended on a tool call without a report, for example at its turn limit, is recorded as cut off. Claude continues a `partial` or `blocked` lane with SendMessage, so it keeps what it has read, and stops a lane with TaskStop before redoing its task.

AgentFleet also adds up the main conversation's tokens per model and day in `~/.claude/agentfleet/main-usage.json` (local, kept 35 days). It reads them from Claude Code's transcripts at each prompt, whether or not usage learning is on.

`agentfleet report` (default: the last 7 days) shows:

- **Per lane and per model:** runs, outcomes (done, partial, blocked, failed, cut off, none), API errors, average tool calls and duration, and tokens.
- **Main conversation:** tokens per model.
- **Estimated cost:** only when prices are known.
- **Reported by gateway:** what your gateway itself reports, when it has a usage endpoint (see below).

Prices come from two places. A gateway that publishes prices in its model list, in OpenRouter's `pricing` format, is priced automatically. Otherwise, or to override a published price, set your own table, in dollars per million tokens (the numbers below are examples):

```bash
agentfleet config prices                                       # show the table
agentfleet config prices claude-opus-5.5=5,25,0.5,6.25        # input, output, cache read, cache write
agentfleet config prices codex-luna=1.25,10                    # cache prices are optional
agentfleet config prices codex-luna=off                        # remove one model
agentfleet config prices off                                   # remove all prices
```

A team preset can carry the same table (see [Preferences and configuration](#preferences-and-configuration)). With prices set, `agentfleet report` and `/brain` show an estimated cost, labelled as an estimate. It counts tokens at your prices; it is not a bill, and gateway discounts, batch pricing or subscription plans are not reflected. A model without a price is named and left out of the total, and cache tokens of a model without cache prices are noted as not priced. A gateway can record a model under its own name, for example `codex-luna` as `gpt-6-luna`; `agentfleet report` lists the names it recorded, so price those. Names match ignoring case, a `[1m]` suffix, and the difference between `.`, `-` and `_`, so a price for `claude-opus-5.5` also covers `claude-opus-5-5`. From 2.11.0 each lane run also records the model it was configured to use, and is priced by that name first, so a price for `codex-luna` covers its runs even when the gateway records them as `gpt-6-luna`. Your own prices win over published ones, model by model.

### Reported by your gateway

Some gateways report spend and limits for the key you use. On a gateway profile, AgentFleet tries three formats once and remembers the one that answers:

- **OmniRoute:** `/v1/me/status` and `/v1/me/sessions` (the key needs the `self:usage` scope).
- **OpenRouter:** `/api/v1/key`.
- **LiteLLM:** `/key/info`.

If the gateway answers none of them, it tries again a day later. A gateway that is down, slow or returning server errors doesn't count as an answer: the figures already shown stay, and it tries again after 5 minutes. Claude subscription profiles are skipped.

The prompt hook refreshes the figures in the background, at most every 5 minutes, so prompts never wait on the gateway. They are saved to `~/.claude/agentfleet/provider-usage.json`, readable only by you. The key goes only to the profile's own gateway URL, the same one Claude Code sends it to; redirects are refused and responses are size-capped.

- **`agentfleet report`** shows a "Reported by gateway" section: the last session the prompt hook checked, today, the week and the month, the budget left, each limit's use, and the number of requests the gateway could not price.
- **`/brain`** shows this session's cost as the gateway reports it, labelled as such, instead of the estimate.
- **The fleet-status band** warns when a budget or limit passes 80%, or when all of a provider's accounts are exhausted, with the reset time.

`agentfleet config provider-usage off` stops the requests and hides the section. AgentFleet never moves lanes to other models because of these figures; the gateway's own routing and AgentFleet's [outage handling](#outages-and-lane-reports) cover failures.

**Claude subscription:** the band warns when the 5-hour or weekly limit passes 80%, using the figures Claude Code gives its status line. Hiding the band holds until use rises another 5%.

---

## Capability suggestions

The `/fleet-suggest` skill and `fleet_suggest.py` engine analyze the current repository to recommend relevant capabilities:
- **Local repository inspection**: Scans project files and configuration locally without network requests and never reads `.env` files or secret values.
- **Curated catalog**: Evaluates a 62-entry catalog (`config/suggestions.json`) including official-marketplace plugins (language servers, MCP server integrations), AgentFleet optional mods, pre-drafted hooks (`format-after-edit`, `protect-secrets`), project skill generators for repeated tasks, and `/init` if `CLAUDE.md` is absent.
- **Project workflow**: For a repository with a GitHub remote, it offers a drafted "Git workflow" section for the project's `CLAUDE.md`: a branch and pull request per feature, the test command to run first, and no commits, pushes or deploys unless asked. It fills in your main branch and test command, shows the draft, and writes it only after you approve. It is not offered once the section exists.
- **Spec Kit**: For a new or small project, it offers [Spec Kit](https://github.com/github/spec-kit), which writes a spec, a plan and a task list before code. It suits new projects and large features; small changes don't need it. Installing it runs `uv tool install specify-cli` and `specify init --here --integration claude`, after you approve.
- **Obsidian and Graphify**: For a project with an Obsidian vault (a `.obsidian/` folder) it offers [MCPVault](https://github.com/bitbonsai/mcpvault), added read-only and for that project only, so Claude can search the notes without the Obsidian app running. For a large repository (1,000 files or more) it offers [Graphify](https://github.com/Graphify-Labs/graphify), which maps how files and functions connect and adds a `/graphify` skill to the project. Both are third-party and installed only after you approve; Graphify needs Python 3.10+ and uv, MCPVault Node.js 20+. Graphify's token-saving figures compare against reading every file whole, so measure it with `agentfleet report` before keeping it.
- **EGM**: For a large repository (300 files or more) or one with design documents (`docs/designs/`, `docs/design/`, `docs/adr/`), it offers Google's [Elephant-Goldfish Model](https://github.com/google/elephant-goldfish-model) (Apache-2.0, not an officially supported Google product): you draft a specification with Claude, then reviewers that never saw the conversation check it before anything is built. Its reviews start several subagents, so use it for designs with consequential decisions, not small fixes. It is not offered once installed.
- **UI skills**: For a frontend project it offers three skills, each fetched at a pinned, reviewed commit and copied into the project's `.claude/skills`, where it loads only when you invoke it. [unslop](https://github.com/heydamir/unslop) (CC BY 4.0) turns AI-looking UI into a designed interface; [prototype](https://github.com/mattpocock/skills) (MIT) builds throwaway prototypes to compare UI options; and the official [shadcn/ui](https://github.com/shadcn-ui/ui) skill (MIT), offered when the project uses shadcn, adds components with the project's own aliases and theme. A skill you already have, in the project or in your home folder, is not offered again. Each is installed only after you approve.
- **Local availability**: Recommends only plugins available in your local marketplaces that are not yet installed.
- **Controlled presentation**: The status band shows one new suggestion at a time ("AgentFleet suggests …"). Opening `/fleet-suggest` marks suggestions seen and clears the band; installed items drop out on the next prompt. Hide remembers the suggestion. The model-facing notice is skipped when the band is enabled, and nothing is installed without explicit selection.
- **Usage learning**: On by default for new installs; existing installs keep their setting and are asked once by the configuration wizard. AgentFleet tallies command names, tool names, documentation sites, and slash commands per project, never prompt text, under `~/.claude/agentfleet/usage/`. Turn it off with `agentfleet config learn off`; run `agentfleet suggest --forget` to erase recorded usage and suggestion history.
- **Management**:
  ```bash
  agentfleet suggest [--project DIR] [--json] [--dismiss ID…] [--seen] [--forget]
  ```

---

## Privacy and routing policy

- **Routing log**: The routing hook writes to a mode-0600 JSONL log (`~/.claude/routing-log.jsonl`). Routed entries record only lane name, routing reason, timestamp, and character count — never prompt text. A `no-match` entry stores at most a 160-character snippet with credential-shaped tokens redacted. Excerpts purge after 14 days; entries purge after 90 days. Rotates at 2,000,000 bytes. Fail-open.
- **Outages, reports, and suggestions**: Outage records (`outages.json`), subagent execution logs (`lane-reports.jsonl`), and suggestions metadata stay completely local to your machine.
- **Instruction check**: `agentfleet instructions` sends the text of your instruction files to your model provider through one Claude Code run, as Claude Code already does each session. It runs only when you ask for it or accept it in the wizard.
- **Usage learning**: On by default for new installs; existing settings are preserved. It records only sanitized command names, tool identifiers, documentation sites, and slash commands without prompt text in `~/.claude/agentfleet/usage/`. Disable with `agentfleet config learn off`; erase with `agentfleet suggest --forget`.
- **Gateway usage**: On a gateway profile, AgentFleet asks the gateway for the spend and limits of your key, using the same URL and key Claude Code already sends requests to, and saves the figures locally in `~/.claude/agentfleet/provider-usage.json` (mode 0600). Disable with `agentfleet config provider-usage off`. See [Reported by your gateway](#reported-by-your-gateway).
- **Local mod safety**: `fleet-status` and `lane-guard` run locally, access no external network, and never read `settings.json`, profiles, or secrets.
- **Optional JEV egress**: The opt-in `fast-jev-compaction` mod transmits main-conversation message text and tool inputs to `api.typesafe.ai` when compaction occurs, with tool results replaced by summary notes. API keys are loaded from `/plugin` or `TYPESAFE_API_KEY`; the configuration wizard can store that variable in the settings environment with hidden input. Preset exports and JEV stats never contain the key.

---

## Safety guarantees

- **Backups before every apply.** All managed files are copied to a mode-0700
  snapshot under `~/.claude/backups/claude-agents-config/` before any write.
- **Rollback.** `agentfleet rollback` (or `install.py --rollback --apply
  [--backup DIR]` from a clone) restores the newest pre-change snapshot;
  `agentfleet rollback --backup DIR` restores a named one. The backup is kept
  until you remove it.
- **Idempotent.** Repeated installs produce the same configuration and
  regenerate no duplicate hooks.
- **Non-destructive.** Uninstall removes only files and hook entries owned by
  this bundle. Unrelated top-level settings and plugin selections are not
  touched.
- **No accidental overwrites.** Existing files without the bundle's ownership
  marker are never overwritten without `--force-owned`.
- **Credential safety.** The scanner checks the bundle for credential-shaped
  literals. The gateway token is the only secret normally needed; keep it in a
  protected environment variable, not in version control, shell history, or
  logs.

`agentfleet uninstall` also removes the `agentfleet` catalog and its plugins
from Claude Code. A rollback to a backup from before 2.1.0 does too. It leaves
agent-brain installed and connected; remove that with `agent-brain uninstall`.

---

## Upgrading from 1.0.0

The installer migrates automatically. It renames lanes that used to encode
vendor model names:

| Old lane name | New lane name |
|---|---|
| `implement-02-gemini-flash` | `implement-fast` |
| `implement-03-agy-opus` | `implement-deep` |
| `implement-04-free-1m` | `implement-cheap` |
| `implement-05-agy-sonnet` | `implement-alt` |
| `review-02-opus` | `review-alt` |
| `review-06-astra` | `review-deep` |

Other numbered lanes are retired. The old `sync-omniroute-models.mjs` hook
script is removed and replaced by `sync-provider-models.mjs`. The model cache
is now `~/.claude/cache/provider-models-cache.json`. All of this happens inside
the same backup/rollback transaction, so the upgrade is reversible.

---

## Development

```bash
# Run the test suite:
python3 -m unittest discover tests

# After editing any bundle file, update the manifest
# (the installer refuses a bundle whose manifest/checksums do not match):
python3 packaging/update-manifest.py

# Build a reproducible release from a git commit, then publish it:
python3 packaging/build-release.py --ref <commit>
# Produces: dist/releases/<version>/agentfleet-<version>.tar.gz, .zip,
#           SHA256SUMS, and dist/releases/latest.json
export AGENTFLEET_DEPLOY_HOST=user@server
sh packaging/deploy.sh --dry-run   # list every change and deletion first
sh packaging/deploy.sh             # upload site/, then archives, then latest.json
```

`deploy.sh` mirrors `site/` with `rsync --delete`, so it only syncs into a web
root that is empty or already carries the `.agentfleet-docroot` marker from an
earlier deploy. Published release archives are never deleted.

`site/`, `packaging/`, `dist/`, `.github/`, and a local `.claude/` are
repository-only and are never part of an installed bundle.

If `agent-brain` is installed (on PATH or in its standard folder) and not
switched off, lanes receive its memory search tool. Otherwise it is omitted
with no functional change.

---

## Contributing and roadmap

See [CONTRIBUTING.md](CONTRIBUTING.md) for setup, project rules, tests, and the
pull request process. The next phase is support for other agent CLIs besides
Claude Code (OpenAI Codex CLI, OpenCode, Kilo Code, Cline); open an issue to
discuss the design before sending code.
