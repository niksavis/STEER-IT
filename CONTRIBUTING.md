# Contribute to STEER-IT

Open a [GitHub issue](https://github.com/niksavis/STEER-IT/issues) for a bug or an idea.

## Run the tests

You need a clone of the repository and Python 3.14 or newer. From the top folder:

```sh
PYTHONPATH=src python3 -B scripts/run_tests.py
```

This runs each test file in its own process. For one file, use `PYTHONPATH=src python3 -B -m unittest tests.test_NAME`. The tests get throwaway state and runtime folders. A test that reaches for your real ones fails at once.

One process of a test run gets at most 2 GB of memory, so that a list without an end fails its own test and does not take the memory of the computer. The limit stands in `tests/process_memory.py`. When a test passed the limit and its memory stays in use, for example in a list of the module, the tests after it get 512 MB more, so that they still run. `scripts/run_tests.py` prints the memory of the largest process in each part.

On GitHub six jobs share the tests: `STEER_IT_TESTS_JOB=0/6` runs the first sixth.

## Try a change with the real Claude Code

Start each trial that runs the real Claude Code through one script:

```sh
python3 scripts/claude_trial.py -- COMMAND ARGUMENT
```

`COMMAND` is your trial, for example a shell script that starts the sessions, looks at them and stops them.

Why: Claude Code keeps its versions in the data folder, and `~/.local/bin/claude` is a link to one of them. With an own `XDG_DATA_HOME`, Claude Code installed itself in the folder of a trial and moved the link there. When the folder was deleted, the `claude` command of the whole computer was gone.

| What the script does | Exit code |
| --- | --- |
| It starts nothing when `XDG_DATA_HOME` names another folder than `.local/share` in your home, or names that folder through a link. | 125 |
| It starts your trial with `DISABLE_UPDATES=1`. This variable blocks [every update of Claude Code](https://code.claude.com/docs/en/env-vars). | |
| It looks where the `claude` command leads before and after the trial. When that changed, it shows both targets and the command that puts the link back, alone on a line. When the old place is gone, it names the folder that must stay until Claude Code is installed again. | 125 |
| The `claude` command leads to the same place. | the code of your trial |
| It got no command. | 2 |
| It cannot start your command. When it is a file, for example in the current folder, it shows how a program and how a script starts. | 127 |
| You press Ctrl+C or Ctrl+\\ in the terminal, or a program sends SIGTERM, SIGHUP or SIGQUIT to the script. Your trial gets it too, and the comparison still runs. | 125, or the code of your trial |

Limits:

- Do not set `XDG_DATA_HOME` inside your trial. The script sees only the environment that it gets.
- Stop every session of the trial before the trial ends. The script does not see what a session does later.
- A background session can start from a process of Claude Code that already runs. It is not known if that process gets the variable. The comparison at the end holds for it too.

## More for a contributor

- [The design](docs/design.md) and its decisions.
- [The skills and agents that STEER-IT brings](docs/pack.md): how they are made and checked.
- [Make a release](docs/release.md): the steps for a maintainer.
- [All pages of the documentation](docs/README.md).
