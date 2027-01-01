# Herdr screens of a Claude Code pane

Real screens for the tests of `steer-it send --deliver` (steerly-ypesc), recorded on 2026-12-11 by steerly-y1mtx with `herdr pane read PANE --source visible` and with `--format ansi`.

- Herdr 0.9.5, Claude Code v2.1.345, model Haiku 5.5, started with `claude --permission-mode default --model haiku` through `herdr agent start` in a new Herdr tab, in an empty scratch folder.
- Each file holds only the input box or the dialog. The banner and the status line are cut, because they hold paths and names.
- The permission prompt and the question dialog were never answered. Each tab was closed with `herdr tab close`, and the file the prompt asked to write was never made.

| File | Screen |
| --- | --- |
| `claude-empty` | an empty input. Claude Code shows a suggestion after `❯`, drawn dim (`ESC[2m`) in the ANSI file. |
| `claude-half-typed` | the text "please look at the", typed with `herdr pane send-text` and no Enter. It is drawn plain. |
| `claude-permission` | the prompt to create a file. Herdr read it as `blocked` only by its fallback rule `legacy_no_prompt_blocker` (priority 300). |
| `claude-empty-named` | an empty input of a session started with `--name pear`, recorded by steerly-ypesc. Claude Code draws the name into the rule above `❯`. |
| `codex-empty` | an empty Codex input (codex-cli 0.177.1, started with `-s read-only -a on-request` in an empty scratch folder outside the workspace, recorded by steerly-jvijs). The mark is `›` in bold, and the hint "Ask Codex to do anything" is dim. |
| `codex-half-typed` | the text "please look at the" in a Codex input, typed with `herdr pane send-text` and no Enter. It is drawn plain. |
| `codex-working` | Codex at work on its one prompt. The input box looks empty, and only the Herdr status `working` (from the terminal title) tells it apart from an idle pane. |
| `codex-approval` | the Codex approval prompt "Would you like to run the following command?" for `printf 'hi' > hello.txt`, with the choices Yes, Yes and don't ask again, and No (esc). codex-cli 0.177.1, model gpt-6-luna, started with `-m gpt-6-luna -s read-only -a on-request` in an empty scratch folder outside the workspace and asked to create a file. Herdr read the pane as `blocked`. The tab was closed without an answer. The header lines with the scratch path are cut. Recorded by steerly-atlph. |
| `codex-folder` | the question of Codex about trust in a folder, recorded on 2027-01-01 by steerly-lnxrvm.25980.74331 with codex-cli 0.180.0 in a tab of STEER-IT with 80 columns. It takes the whole screen, so nothing stands above it. The folder name is replaced. There is only the text file. |
| `copilot-trust` | the "Confirm folder trust" dialog of Copilot CLI (model claude-haiku-4.5), never answered. It opens before the input, also with `--add-dir` for that folder. The input screens below were recorded after the person answered it with "Yes, and remember this folder". |
| `copilot-empty` | an empty Copilot input, `❯` between two rules. Copilot CLI v1.0.125, model MAI Code 2 Flash, started with `copilot --model mai-code-2-flash` and no allow flag in an empty scratch folder outside the workspace that the person had trusted. Herdr read the pane as `idle`. The banner and the line with the folder path are cut. Recorded by steerly-atlph. |
| `copilot-half-typed` | the text "please look at the" in a Copilot input, typed with `herdr pane send-text` and no Enter. Herdr still read the pane as `idle`, so only the screen shows the text. |
| `copilot-permission` | the Copilot prompt "Do you want to run this command?" for `printf hi > hello.txt && cat hello.txt`, with the choices Yes, Yes and don't ask again, and No. Started with `-i` and a prompt that asked for that file. Herdr read the pane as `blocked`. The tab was closed without an answer, and the file was never made. The folder path in the second choice is replaced by SCRATCH, so that line is shorter than the box. |
| `claude-stashed-named` | an empty input of a session with a name after Ctrl+S on a typed draft: `draft stashed` stands right above the frame. This file and the next seven were recorded on 2026-12-27 by steerly-kcxcvm with Claude Code 2.1.358, and there is only the ANSI file. |
| `claude-stashed` | the same in a frame without a name. After text was deleted before, Claude Code writes `ctrl+y to paste deleted text ·` in front of `draft stashed`. |
| `claude-stashed-48`, `claude-stashed-44`, `claude-stashed-22` | the same in windows with 48, 44 and 22 columns, recorded in tmux and not in Herdr. Claude Code cuts the words in front of `draft stashed` and keeps 2 blanks at both ends. |
| `claude-half-typed-unnamed` | typed text without Enter in a frame without a name. |
| `claude-command-unnamed` | the typed text `/compact` in a frame without a name. Claude Code draws a command in a color, and the `❯` before it plain. |
| `claude-agents-empty` | the empty input of `claude agents`. The `❯` and the hint have one color. |
| `claude-question` | a question dialog of the AskUserQuestion tool. Herdr read it as `blocked` by `live_blocked_form`. |

The `.txt` file and the `.ansi` file of one screen come from different sessions, so the suggestion text differs between them.
