# Contribute to STEER-IT

Open a [GitHub issue](https://github.com/niksavis/STEER-IT/issues) for a bug or an idea.

## Run the tests

You need a clone of the repository and Python 3.14 or newer. From the top folder:

```sh
PYTHONPATH=src python3 -B scripts/run_tests.py
```

This runs each test file in its own process. For one file, use `PYTHONPATH=src python3 -B -m unittest tests.test_NAME`. The tests get throwaway state and runtime folders. A test that reaches for your real ones fails at once.

On GitHub three jobs share the tests: `STEER_IT_TESTS_JOB=0/3` runs the first third.

## More for a contributor

- [The design](docs/design.md) and its decisions.
- [The skills and agents that STEER-IT brings](docs/pack.md): how they are made and checked.
- [Make a release](docs/release.md): the steps for a maintainer.
- [All pages of the documentation](docs/README.md).
