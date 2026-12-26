# Design notes

## Sessions that keep running when their window closes

Claude Code keeps a session running in its own background service. `claude --bg` starts it and `claude attach` opens it in a window (measured on 2.1.336). STEER-IT starts, lists, opens and stops such a session through the unmodified client. The sockets of STEER-IT are files that only this user can open. A program that can reach the socket of the engine behind the tabs could type into a session, also an answer to a permission prompt. The socket of the open cockpit takes no key and no text. It answers one question, `steer cockpit state`, and checks who asks before it answers.

At a start, STEER-IT passes no permission mode or tool of its own. It passes the prompt file, the agent and the model that the person gives, as arguments of `claude --bg`. The shared facts stand before the text of the prompt file. The prompt is in the process list while that command runs, so it holds no secret. It takes a lock before it starts a session, and it refuses a name that a running session has. A second process that resumes a running session makes a copy of it, so STEER-IT resumes a session in two cases only: `steer move` and `steer restart` end the process first and wait until it is gone. There they pass a permission mode, because a resume without one takes the default mode, which can ask the person less (measured on 2.1.355).

Any program of the same user can run `claude attach` and type. STEER-IT does not close that gap. It adds no new one.

Codex keeps a session running in its own background service too (measured on 0.174.0). `steer-it start --tool codex` opens Codex in the window, `attach` runs `codex resume`, and `stop` runs `codex archive`. Codex takes no name at the start, so STEER-IT uses the session id. When the background service is off, the session ends with its window.

STEER-IT starts and resumes Codex inside bubblewrap. It uses `--no-daemon`: the shared background server of Codex runs commands outside bubblewrap (measured on 0.174.0). Without `--full-access`, STEER-IT also gives Codex an explicit sandbox as a permission profile, `workspace-write` for a start and `read-only` for a resume when the person names none. With each of these sandboxes, STEER-IT also sets `approvals_reviewer="user"`. Without it, a fresh start with `workspace-write` shows "Approve for me" in `/status`, and a second agent of Codex can then approve in the place of the person. With it, `/status` shows "Ask for approval" (both measured on 0.180.0). This is the general setting only: Codex also has one for all apps and one for each app, and STEER-IT leaves those alone. The profile alone is not enough: while a command runs, it can read a file that Claude Code renames into place (measured on 0.178.0). In that sandbox `git commit` and `uv run` fail, because the `.git` folder and the cache of uv are read-only. Codex can ask the person to run such a command outside its sandbox. The command then still runs inside bubblewrap.

Copilot has no background service, and its process ends with its window (measured on 1.0.120). `steer-it start --tool copilot` opens `copilot` in the window and gives it a name, `attach` runs `copilot --resume` with the folder of the STEER-IT roles, so that Copilot finds the role of the session again, and `stop` ends its process. `attach` refuses a session that runs in another window.

Copilot has no start option that hides one folder, and its own sandbox covers only shell commands. STEER-IT changes no Copilot configuration. So it starts Copilot inside bubblewrap, which puts an empty folder over the private facts, the data of Claude Code and Codex, and each `.basicly-local` and `.orchestrator` folder in the start folder or above it. The Codex permission profile denies the same folders. STEER-IT does not pass `--sandbox`, because hooks of the person can fail in it. Copilot asks before it changes anything. With `--full-access` STEER-IT passes `--allow-all`, and bubblewrap is then the only limit. It stops reading by accident, not on purpose. A program outside bubblewrap, such as tmux, is not hidden, and neither is what it can read.

Inside Herdr, STEER-IT opens one tab per session. It saves the tab id and the name in its state folder, and closes only a tab that still has that name. bubblewrap hides the Herdr socket from Codex and Copilot, so the Herdr hook of Codex cannot report its session. STEER-IT reads the tab from the environment of the Codex process that holds the session lock, so `stop` works by name. Herdr still shows a waiting Codex and Copilot as blocked (measured).

A server of STEER-IT comes only when a tool needs one. Then it takes a lock before it starts, and its socket is for this user only. The cockpit is such a server while it is open. A second cockpit does not get the lock and has no socket.

## Shared facts

The facts are in files of this user, next to the event log. They go into the first message, marked as data. They never go into the system prompt, because text from other sessions must not get its authority. A session without a first message gets one fixed line in the system prompt that names `steer-it facts`.

STEER-IT checks a fact when it is added and again at each start, because any program of the same user can change the file. An agent can also remove a fact, so `remove` keeps the text and `restore` brings it back. Only a person can restore what a person removed, so that no agent brings a bad fact back against the person. The same holds when STEER-IT cannot see who removed it.

Facts are in four folders, because Codex can be refused a folder and not a line. One holds the private facts, one the facts that are not private, and one each the facts that Codex and Copilot add. Codex and Copilot can write only in their own folder, so they cannot change the other facts. STEER-IT passes a permission profile with the start of Codex. The profile extends the sandbox that the person chose, refuses the folder with the private facts and opens the folder for Codex. It replaces `--sandbox`, because Codex ignores the profile when `--sandbox` is there (measured on 0.174.0). The start also names the sandbox as `sandbox_mode`, so that a Codex that does not know the profile still starts in a sandbox. STEER-IT changes no Codex configuration file.

## Core and plugins

The core holds the running sessions, approvals, the permission limit, the rate limit and the event log. Today it holds the running sessions and the event log. A plugin never approves a request. The event log has the time, the tool and the session id, and no text.

Version 1 has two plugin contracts, as modules of this repository. Loading code from elsewhere waits for a third user.

- **Driver:** `read` lists the sessions of one tool. `start`, `attach` and `stop` are optional, and STEER-IT refuses a missing one by name.
- **View:** it gets the sessions after the privacy rules and shows them. The text, the JSON and the watch list are the first three.

What other harnesses suggest:

- "Everything is a plugin": STEER-IT takes plugins for drivers and views. It refuses plugins for approvals and limits.
- A minimal harness: STEER-IT takes a small prompt and few tools as an experiment on a fixed task set. It refuses to run without approval prompts.

## A guard for answering prompts from outside

STEER-IT shows permission requests. It does not answer them. Every agent runs as the same user as the person, so an agent can run each command that the person can run. If a local command could answer a prompt, an agent could approve its own request.

An answer therefore needs a step that only a person can do. Candidates, none of them built or tested:

1. **A security key that must be touched.** The key signs the exact request, and STEER-IT checks the signature. An agent can ask for a signature, but it cannot touch the key. Risk: the person touches the key out of habit, for a request that they did not read.
2. **A passkey on a phone.** The phone shows the exact request and signs the answer after a fingerprint or a face check. The agent has no access to the phone. Risk: it needs a connection from the phone to the computer.
3. **A second user account on the computer.** Only that account can answer, and the agents cannot log in to it. Risk: an agent that can use `sudo` without a password gets past it.

A password typed in a terminal is not enough. A program of the same user can read the terminal.

Two conditions hold for each candidate:

- The signature covers the request that the hook received from the coding tool, never the text that STEER-IT recorded. Any program of the same user can write such a record.
- The program that checks the answer, its settings and its list of keys belong to another user account. Otherwise an agent can change them. (Replaced by the decision on the verifier user of 2026-12-13, below.)

Recommendation: the phone passkey, because the person reads the request on a screen that no agent controls.

### Spike of 2026-12-12: where the answer step runs

Record steerly-u1elm.26526. One Claude Code 2.1.346 session ran in a new scratch folder outside the repository, with a test hook in the settings of that folder only. The prompt asked it to run `mkfifo` once. The folder was deleted after the spike. Each result is also a comment on the record.

Spike result A: the PermissionRequest hook gets the exact request. Command: a PermissionRequest hook (matcher `Bash`, `timeout` 3, `onFailure` `block`) that appends its standard input to a log. Output: `hook_event_name` "PermissionRequest", `session_id`, `tool_name` "Bash", `tool_input.command` with the exact command, `permission_mode` "default". Meaning for the signer: the hook can hash the exact session, tool and command, and the signature covers that hash, as the first condition above asks.

Spike result B: a PermissionRequest hook does not keep the dialog away while it waits, and a PreToolUse hook does. Commands and output:

- The PermissionRequest hook denies at once. The session printed "Permission denied for Bash: spike: denied by the test hook", and no dialog was seen.
- The PermissionRequest hook sleeps 20 s, with `timeout` 3 and `onFailure` `block`. At 1 s the screen showed the normal dialog "Do you want to proceed? 1. Yes … 4. No" beside the running hook. At 3 s it ended with "timed out; blocking because onFailure is "block"".
- A PreToolUse hook (matcher `Bash`, `timeout` 15, `onFailure` `block`) sleeps 8 s and returns `permissionDecision` "deny". For 8 s the screen showed only "running PreToolUse hook", with no dialog. Then it printed "Permission denied for Bash: PreToolUse:Bash hook error: spike: PreToolUse denied after 8 s". The PermissionRequest hook did not run.
- The same PreToolUse hook returns `permissionDecision` "allow" after 4 s. No dialog showed, the command ran, and its exit code was 0.

Meaning for the signer: while a PermissionRequest hook waits for the person, the normal dialog is open, and any program of the same user can answer it. So the answer step is a PreToolUse hook. It waits for the signed answer, returns "allow" or "deny", and with `onFailure` `block` a missing answer is a deny. The rest of the frame stays: the hook hashes the exact request, a verifier that runs as a second user account owns the keys and checks the signature, and the hook entry is in the managed settings of Claude Code, which belong to root, so that an agent of the same user cannot remove it. (The second user account is replaced by the decision on the verifier user of 2026-12-13, below.)

Spike result C: Windows Hello was not measured, because a machine policy blocks it. Command: `powershell.exe -NoProfile -ExecutionPolicy Bypass -File avail.ps1`, a script that only asks whether Windows Hello and its key store are available, and shows no prompt. Output: "cannot be loaded because running scripts is disabled on this system". `Get-ExecutionPolicy -List` shows `MachinePolicy` Restricted and `UserPolicy` Restricted. The block was not worked around. Meaning for the signer: Windows Hello is no longer the default signer. The next signer to measure is the phone passkey.

Next signer: a phone passkey. The verifier serves the page that shows the request and asks the phone for the passkey. So the request text never comes from a program of the same user as the agents. A passkey itself does not show custom text on the phone. The person reads the request on the page that the verifier serves.

Open question: which WebAuthn origin a phone accepts for this page without a public service. WebAuthn needs a secure origin. The browser checks that the relying party id fits that origin; what a phone that signs through the hybrid transport checks on its side was not established. The answer decides whether the passkey works on one computer with no service on the internet.

### The gate hook, built 2026-12-13

Record steerly-q2c9pb. `steer-it-gate` is the PreToolUse hook that the spike asked for. It is a command of its own, so that it does not load the rest of STEER-IT. It reads the hook event on standard input to the end. It sends the session id, tool name, exact tool input and folder of the call to the STEER-IT server, and it waits up to `--wait` seconds, 300 by default, for an answer that the person signed. Only a signed answer for that exact call allows it. The gate itself turns these outcomes into a deny with exit code 2: no server, a timeout, a reply it cannot read, input that is not a PreToolUse event, a wrong argument, any Python error after start, and the signals it handles (TERM, INT, HUP, ALRM, PIPE, QUIT, USR1, USR2, XCPU, XFSZ, VTALRM, PROF). An alarm ends the gate with exit code 2 at `--wait` plus 10 seconds. It cannot cover a failed import before it starts, a signal that arrives while the interpreter starts and imports the gate, before `main` sets the handlers, SIGKILL or SIGSTOP, or a blocking system call that delays its handlers. A signal in that window ends the gate with the default action, not exit code 2 (record steerly-050a0w). For those, `onFailure` "block" on the hook object is the control. After a signed allow, the gate blocks the signals it handles, clears the alarm, writes the allow and exits 0, so no handler runs after the allow is written. Exit code 2 blocks the call in Claude Code. Without `onFailure` "block" on the hook object, a hook that exits 1 or that a signal ends only reports an error, and the call goes on.

The gate ignores `STEER_IT_VERIFIER_DIR` and `XDG_RUNTIME_DIR`, because the env block of a project settings file can set them. It finds the server socket from the user id alone. Before it sends the call, it reads the user id of the server process from the socket (`SO_PEERCRED`). It refuses a server that does not run as its own user. The server checks the user id of each client in the same way, and it drops a client of another user without an answer. The server moves `server.log` to `server.log.1` at start when the log is larger than 1 MiB or is a symbolic link, and it opens the log without following a link. While it runs, it writes to the log only when it fails.

Preconditions before any settings file runs the gate, from the security audit of 2026-12-13:

1. The hook command is the absolute path of the interpreter of the installed STEER-IT tool, never a checkout, run as `python3 -I -m steer_it.gate`. Otherwise the env block of a project settings file (`PYTHONPATH`, `PATH`), or the working folder can replace the gate. The installed tool belongs to the person, so an edit of it can still replace the gate (decision on the verifier user, below). `LD_PRELOAD` and `BASH_ENV` also reach the shell that runs a hook command, so it must be checked whether Claude Code passes the env block to hook processes.
2. The hook object, the one that holds `command` inside `hooks`, has `onFailure` "block", and a `timeout` of at least `--wait` plus 15 seconds. On the matcher object the field has no effect. `steer-it doctor` warns when the gate hook object lacks it.
3. A spike checks what Claude Code does with a PreToolUse hook that exits 1, that a signal ends, whose standard input it cannot write to the end, and that exits 2 after it wrote an allow. Measured on 2026-12-14 with Claude Code 2.1.347 (`claude -p --settings`, a Bash call that touches a marker file, record steerly-050a0w): a hook that exits 1 or ends by SIGTERM lets the call run, also with `onFailure` "block" on the matcher object. With `onFailure` "block" on the hook object, both block the call. Exit code 2 blocks the call in every case. The standard input case and the exit 2 after an allow are not measured yet.
4. Dropped by the decision on the verifier user below: the server and the gate run as the person's user, and the gate accepts only a server of its own user id.
5. Any process of the person's user can read the hook event out of the gate's standard input through `/proc/PID/fd/0`, stop the gate with SIGSTOP, and write a harmless call in its place. The person would then sign the harmless call, and Claude Code would run the original one. The gate cannot prevent this. The tool calls of the agents must run under a user id other than the person's, or the event must reach the gate on a path that the person's user cannot read or write. Until this is settled, the gate does not protect against a program of the person's user that already runs.

Decision of 2026-12-13 on precondition 5 (principal, option B, record steerly-u1elm.26526): version 1 protects against agents that make mistakes, not against an agent that attacks the input of the gate under the same OS user. Version 1 does not run the agents under a second OS user. Reasons: the install and setup on a user's machine stay simple, and STEER-IT does not run on Linux only, while a second OS user and `/proc` are Linux answers. The hardening is record steerly-tpsxfi, for a later version. Any fix there must also work on Windows and macOS.

Decision of 2026-12-13 on the verifier user (Orchestrator, option (b), records dev-j6oqo and steerly-u1elm.26526): the server and the gate run as the person's user, and no second OS user exists. An architect review (opus, read-only) compared four options:

| Option | Admin rights | What it adds or loses |
| --- | --- | --- |
| (a) the user `steer-it-gate` owns the server and the keys, and the hook entry is in the managed settings | yes, on each OS | the old frame; macOS and Windows need a service account each |
| (b) the server runs as the person and checks the passkey assertion, and the hook entry is in the user settings | no | the mistakes in the list below fail open until their controls exist |
| (c) the gate checks the assertion itself | no | as (b), with more code in the hook and no gain |
| (d) (b) plus the hook entry in the managed settings | once, optional | as (b), and a project cannot turn the gate off |

Under decision B the second user buys nothing against an attack, because a process of the person's user can already swap the call before any verifier sees it (precondition 5). Against mistakes it buys little that controls under the same user cannot buy. What (b) loses, and what B does not accept, are mistakes that make the gate fail open: an agent writes the user settings and drops the hook entry, a project settings file sets `disableAllHooks`, a dev server from a checkout or a server of an older STEER-IT version takes the socket, the gate is installed from a checkout, an edit changes the installed tool, or a key entry lands in the passkey folder without a registration. A killed server fails closed. A deleted passkey folder fails closed for answers, but the page then accepts a first registration that no other passkey approves. What (b) still stops: an accidental allow, because the passkey check needs user verification on the phone; an allow by command, because `steer-it answer` refuses every caller; an allow carried over to another call, because the challenge binds the call hash and a nonce; and an edit of the gate's own setup through a tool that the hook matcher covers, because that edit waits for the person too.

The controls of (b):

1. The server socket has no operation that answers a request, and the verifier has no raw-signature answer. Built 2026-12-13. Only the passkey route of the page answers a call (record steerly-k0j89r).
2. Each key is bound to a passkey credential id and to EC P-256 at registration. Not built (record steerly-p565br).
3. The gate accepts only a server of its own user id. Built 2026-12-13.
4. The hook command is the installed STEER-IT tool, run with `-I`, never a checkout (precondition 1).
5. `steer-it doctor [FOLDER...]` warns when the user settings of Claude Code have no PreToolUse entry that runs the gate, when that entry is not the installed STEER-IT tool run with `-I -m steer_it.gate`, when the hook object of that entry has no `onFailure` "block" (record steerly-050a0w), when a settings file sets `disableAllHooks` (the user settings, the managed settings, and `.claude/settings.json` and `settings.local.json` in each folder and its parents up to its git root, so also a file that a `git pull` brought in), when a settings file cannot be read, and when the server does not run from the installed tool. It exits 1 on a warning. A missing server is a note, because then the gate denies every call. It only warns: it does not stop Claude Code from reading such a file. Built 2026-12-13 (record steerly-20tvmj).
6. The gate refuses some agent calls that would turn it off, before it asks the person, and no signature can allow them: a Write, Edit or MultiEdit whose new text holds `disableAllHooks` or `allow`, of a `settings*.json` file in a `.claude` folder, of the user settings in `CLAUDE_CONFIG_DIR`, or of the file that a symbolic link at `~/.claude/settings.json` points to; and a Bash command that names `disableAllHooks` or `.claude/settings` and can write. A command counts as read-only, and goes to the person like any other call, only when every part of it joined by `;`, `&&`, `||` or `|` starts with `cat`, `head`, `tail`, `rg` (without `--pre`), `grep`, `jq`, `ls`, `wc`, `diff`, `stat`, `file`, `sha256sum` or `git diff`, `git show`, `git log`, `git status` or `git blame` (without `--output`), and it has no redirect other than to `/dev/null` or `2>&1`, no command substitution, no subshell and no second line (record steerly-tmgsgm). The person makes such a change by hand. Built 2026-12-13. Measured in a live Claude Code run with the real gate as the hook in a scratch user configuration: an Edit, a Write and a Bash redirect that tried to add `disableAllHooks` or an allow rule to the project's `.claude/settings.json` were refused, and the file stayed unchanged. Limits, where the call goes to the person's signature instead: a shell command that writes the file without naming that path (a glob, `find`, a script, `cd .claude` first, a `git checkout` of the folder); an Edit that only flips an existing value, or that adds a rule to an allow list without the word `allow` in its new text; an Edit that drops the gate's hook entry; other tools that write files, such as MCP file tools or a tool that runs a script; and a `--settings` file. Outside the gate: a settings file that a project already has or that a `git pull` brings in (`steer-it doctor` warns about it), a tool outside the hook matcher, other agent tools such as Codex or Copilot, and on a port to macOS or Windows, file names in another case.

Spike D1, measured 2026-12-13 with Claude Code 2.1.346 under `dontAsk`, a logging PreToolUse hook in the user settings of a scratch configuration (`CLAUDE_CONFIG_DIR`), a trusted scratch project and `claude -p` runs that `touch` a marker file:

| Case | Hook calls | Command ran |
| --- | --- | --- |
| hook allows | 1 | yes |
| hook denies with exit 2 | 1 | no |
| hook gives no decision | 1 | no, `dontAsk` denies it |
| project allow rule `Bash(touch:*)`, hook gives no decision | 1 | yes |
| project allow rule, hook denies | 1 | no, the hook wins |
| project `disableAllHooks`, no allow rule | 0 | no, `dontAsk` denies it |
| project `disableAllHooks` and the allow rule | 0 | yes |
| the same, with the hook entry in a `--settings` file | 0 | yes |

So a project settings file with `disableAllHooks` and an allow rule turns the gate off without a message, and the call runs. A hook entry in the user settings or in a `--settings` file cannot stop this. Only the managed settings are left: text in the Claude Code 2.1.346 program says that managed hooks run even under a `disableAllHooks` that is not managed (sourced, not measured). That is option (d), and it needs admin rights once. Decision of 2026-12-13 (Orchestrator, dev-j6oqo): not now, because the principal chose B to keep the install free of admin setup, and under the mistake-only threat model the bypass needs a settings file with `disableAllHooks` and an allow rule. Control 6 refuses the agent edits in its list and sends the other edits that it misses to the person to sign; a file that a project already has is left to the warning of `steer-it doctor`. Option (d) stays a later opt-in (record steerly-tmob7k). Spike D4 is dropped. The gate code is Linux-only today (`/run/user`, `SO_PEERCRED`, `fcntl`, `signal.alarm`), so a port to macOS and Windows is work in every option.

### The passkey check, offline part, built 2026-12-13

Record steerly-p565br. `steer_it.webauthn.checked` checks a WebAuthn assertion for one open request. The challenge is the SHA-256 of `steer-it-verifier:HASH:NONCE`, so each assertion belongs to one exact call and one nonce. The check refuses an assertion unless the client data has the type `webauthn.get`, the expected origin, that challenge and no cross-origin frame, the authenticator data starts with the SHA-256 of the expected relying party id, and its flags show user presence and user verification. Then openssl checks the signature over the authenticator data and the SHA-256 of the client data, with each public key in the keys folder. Since steerly-k0j89r the check takes one public key: the stored passkey whose credential id the assertion names (`webauthn.checked_with`). No path tries every key in a folder. A verifier that has no origin, relying party id and passkey folder set refuses every assertion.

### The passkey page, built 2026-12-13

Record steerly-74w04p, part of steerly-p565br. The STEER-IT server serves a page on 127.0.0.1 at the port that `$XDG_CONFIG_HOME/steer-it/config.toml` names under `[page] port`, 8799 when it is missing. Its origin is `http://localhost:PORT`, the relying party id is `localhost`, and the server writes the origin to the file `page` in its folder. `steer-it server start` fails with a message when the port is taken. The page lists each open call with its tool, session, folder, time and full input. The server writes this list into the HTML with every value escaped, so a tool input that holds HTML shows as text. `/pending` gives the same list as JSON. The page answers only a request whose `Host` is exactly `localhost:PORT`, so that a web site in the person's browser cannot read the open calls through another host name. Every answer sends a content security policy with no inline script, `nosniff`, `no-store` and no referrer. The answer route is the section "Passkey answer route" below.

### Passkey registration, built 2026-12-13

Record steerly-ep08v0, part of steerly-p565br. The page at `/register` registers a passkey with WebAuthn. The server issues a challenge that is good for one use within 180 seconds. It accepts a registration only when the client data has the type `webauthn.create`, that challenge and the page origin. The authenticator data must start with the SHA-256 of `localhost`, show user presence, user verification and attested data, and name the same credential id. The key must be ES256 on P-256, and the COSE key in the authenticator data must hold the same x and y as the public key that the browser gives. STEER-IT keeps no attestation statement, so it does not prove which authenticator made the key. Each key is stored in `$XDG_CONFIG_HOME/steer-it/passkeys` (mode 0700), in a file named by the SHA-256 of its credential id, with its algorithm, curve, transports, attachment and backup flags. The attachment is only recorded: a browser reports none for a signature through hybrid (spike D3), and a platform passkey or a USB key is a valid fallback. `steer-it doctor` lists the stored passkeys.

Who may register: the first passkey only while none is stored, and each later one only after an answer from a stored passkey. Nothing authenticates the first registration. Under decision B a program of the person's user could register its own passkey first, or write a key file into the folder. Neither is a mistake that an agent makes by accident. `steer-it doctor` shows every stored passkey. `steer-it watch` and `steer-it doctor` show each passkey that was added, removed or replaced, until the person confirms it with `p` in `steer-it watch` (record steerly-mkkbcg). This only tells the person. It stops nothing, because a program of the same user can also confirm the change, edit the saved list or change STEER-IT. A change that comes and goes while no `steer-it watch` is open is not seen. The registration expects the COSE key in the canonical CTAP2 order; an authenticator that writes it in another order is refused, and the live run on the phone will show whether that happens.

No settings file runs the gate yet. With no signer, it would deny every tool call of every session. It goes into the user settings of Claude Code only after spike D1 and its `disableAllHooks` measurement, with a diff that the principal approves, and the passkey page comes after spikes D2 and D3.

### Passkey answer route, built 2026-12-13

Record steerly-k0j89r, part of steerly-p565br. Each open call on the page has a button "Allow with passkey". The script `/page.js` asks `POST /answer/options` for the challenge of that call: the SHA-256 of `steer-it-verifier:HASH:NONCE`, with the ids of the stored passkeys. The browser asks the passkey for a signature with user verification, and the script sends it to `POST /answer`. Both routes take only a request whose `Host` is `localhost:PORT` and whose `Origin` is the page origin. The server looks up the stored passkey by the credential id of the answer and checks the answer with that one key. A good answer allows the call once, and the gate exits 0 with the allow. An answer of a credential id that is not stored, or one that is not readable, is refused without a count. A check that cannot run, for example when openssl is missing, does not count either. Each answer reserves its place under the limit before its check runs, so answers sent at once cannot check more than the limit. An answer from a stored passkey that fails the check counts toward the limit of failed answers for that call (`FAILED_LIMIT`). A refused answer leaves the call open until the gate waits out and denies. The test `tests/test_route.py` runs the gate, the socket, the book and the page in one process with an openssl software authenticator.

#### Live run plan with the phone

The principal runs this once on this computer, with the browser on Windows that ran spikes D2 and D3. No real Claude Code settings file changes; the gate runs only in a scratch config folder.

1. Install steer-it from main after the merge, then run `steer-it server stop` and `steer-it server start`.
2. Open `http://localhost:8799/register` and press the register button. Choose the phone and scan the QR code. Pass: the page says the passkey is stored, and `steer-it doctor` lists one passkey.
3. Make a scratch config folder: `export CLAUDE_CONFIG_DIR="$(mktemp -d)"`. Write `$CLAUDE_CONFIG_DIR/settings.json` with one PreToolUse hook, matcher `Bash`, whose command is the first line of `steer-it` without `#!`, then `-I -m steer_it.gate`, and give that hook object `"onFailure": "block"` and a `timeout` of 330. `steer-it doctor` names the exact command and warns when `onFailure` is missing.
4. In a scratch folder, start `claude`, log in, and ask it to run the shell command `echo steer-it-phone-ok`.
5. Open `http://localhost:8799/`. Check that the call shows exactly `echo steer-it-phone-ok`. Press "Allow with passkey" and confirm on the phone. Pass: the page says "Allowed. The call runs now." and Claude Code prints `steer-it-phone-ok`.
6. Ask for a second command. Press "Allow with passkey" and cancel on the phone. Pass: the call stays on the page. Then wait. Pass: the gate waits out (`12:WAIT = 300` seconds in `src/steer_it/gate.py`) and Claude Code reports the call as denied.
7. Record the result on steerly-p565br. Remove the scratch config folder. Keep the passkey, or delete it on the phone and in `$XDG_CONFIG_HOME/steer-it/passkeys`.

Not covered by this run: macOS (Safari, Touch ID, iCloud Keychain) and a Linux desktop browser, because no such computer is here. They stay open criteria on steerly-p565br.

### Gate shadow mode, built 2026-12-13

Record steerly-h0k0z6. The principal wants the gate tested on real work. In shadow mode the PreToolUse hook runs `python -I -m steer_it.shadow` instead of `steer_it.gate`. It blocks nothing, needs no signature and does not talk to the STEER-IT server. For each Bash, Edit, Write or MultiEdit call it checks the rules below. Each hit is one line in `$XDG_STATE_HOME/steer-it/gate-shadow.jsonl` (folder 0700, file 0600): the time, the session, the folder, the tool, the rule, the matched text (at most 160 characters) and the SHA-256 of the tool input. The full input is not logged. The hook prints nothing and exits 0 for every input, including an error, so Claude Code goes on with its usual permission flow. `steer-it gate report [--days N] [--json]` counts the hits per day and rule. `steer-it doctor` gives a note, not a warning, when the user settings run the shadow hook. With only the shadow hook it ends with a shadow-mode line, not "nothing found that turns the gate off", and its note on a missing STEER-IT server says that shadow mode needs none (record steerly-u1elm.66903).

The rules are the principal items of AGENTS.md "What stays with the principal" (workspace PR 109): force-push, history rewrite (rebase, filter-branch, filter-repo, commit --amend), `reset --hard`, `git clean` (not `-n`), `checkout -- path`, `restore` (not `--staged` alone), stash drop or clear, `rm` with recursive and force flags, `branch -D` and `worktree remove --force` (rule delete-unmerged), a change of repository visibility, and an edit of a rule file (Claude Code settings and hooks, managed settings, AGENTS.md, CLAUDE.md, Codex config). Push, merge and network calls are not principal items. Limits: the rules read the command text, so a command built at run time (a script, `eval`, a variable) is not seen. Whether a branch holds work saved elsewhere, and whether an AGENTS.md or CLAUDE.md edit belongs to the session's own record, the hook cannot tell; it logs these and the report shows them. Control 6 does not run in shadow mode.

Cost (measured on this computer, 50 runs each, `python -I` from a venv as the hook runs it): a bare `python -I -c pass` takes 6.7 ms median. The shadow hook takes 15.6 ms median and 17.2 ms at p95 for a Bash call, and 15.8 ms for an Edit call, with or without a hit. Claude Code starts each hook through a shell, which adds a little more. The matcher `Bash|Edit|Write|MultiEdit` keeps every other tool off the hook.

Real gating comes later, per rule, after the principal reads the report.
