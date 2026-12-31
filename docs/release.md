# Make a release

These steps publish a new version of STEER-IT. Run them in one Bash shell, in a clone of the repository with the remote `origin`. You need `git`, `uv` and `gh`, signed in with the right to write here.

Two steps cannot be taken back, because other people see the result at once: the tag and the release page. Do them only after the maintainer said yes to the exact commit, the exact commands and the text of the page.

## 1. Raise the version

In one pull request, write the new number in `pyproject.toml` and in the `steer-it` entry of `uv.lock`. Merge it. Then name the commit to publish. It is the merge commit, or a later commit on `main`.

```sh
set -euo pipefail
version=0.0.31
commit=FULL_COMMIT_ID
repo=niksavis/STEER-IT
```

With `set -e`, the shell closes when a step fails. Then nothing after it runs. Open a new shell and set the names again, also `work` and `wheel` when step 3 is done. Before the tag is on GitHub, always repeat step 2, then only the steps that are not done.

When the tag is on GitHub, step 2 stops, because the tag exists. Run this check in its place, and then only the commands after `git push` that are not done:

```sh
git fetch origin "refs/tags/v$version:refs/tags/v$version"
test "$(git rev-parse "v$version^{commit}")" = "$commit"
```

## 2. Check the commit

```sh
git fetch origin main --tags
git merge-base --is-ancestor "$commit" origin/main
test "$(git show "$commit:pyproject.toml" | sed -n 's/^version = "\(.*\)"$/\1/p')" = "$version"
tags=$(git ls-remote --tags origin "refs/tags/v$version")
test -z "$tags"
gh run list --repo "$repo" --commit "$commit" --workflow basicly-gates --event push --json conclusion \
  --jq 'length > 0 and all(.[]; .conclusion == "success")' | grep -x true
```

The last command prints `true` only when the gates ran on this commit and are green. A red, a running and a missing run stop here.

## 3. Build and try the package

Build from the commit in a new empty folder, not from your working folder. Then no file that is not in Git gets into the package.

```sh
work=$(mktemp -d)
mkdir "$work/source" "$work/dist" "$work/home"
git archive "$commit" | tar -x -C "$work/source"
uv build --wheel --out-dir "$work/dist" "$work/source"
wheel="$work/dist/steer_it-$version-py3-none-any.whl"
sha256sum "$wheel"
env -i HOME="$work/home" PATH="$PATH" uv tool install "$wheel"
env -i HOME="$work/home" PATH="$PATH" "$work/home/.local/bin/steer" --version
```

The last line prints `STEER-IT` and the new number.

## 4. Write the notes

Write them in `$work/notes.md`, in this order:

1. what a person gets, the most important first;
2. what they must do or will notice after the update;
3. what is not covered: each known gap, and if the version before has it too;
4. what was not run;
5. the command to install and the link to all changes.

Say only what is in the commit. Promise nothing that comes later.

## 5. Ask for the yes

Show the maintainer the commit, the notes, the checksum of the package and the commands of step 6. Go on only after a yes.

## 6. Tag and publish

```sh
test -s "$work/notes.md"
test -f "$wheel"
git tag -a "v$version" "$commit" -m "STEER-IT $version"
git push origin "v$version"
gh release create "v$version" "$wheel" --repo "$repo" --verify-tag --title "STEER-IT $version" --notes-file "$work/notes.md"
```

## 7. Check what people get

```sh
mkdir "$work/public" "$work/home2"
gh release download "v$version" --repo "$repo" --dir "$work/public"
cmp "$wheel" "$work/public/steer_it-$version-py3-none-any.whl"
address="https://github.com/$repo/releases/download/v$version/steer_it-$version-py3-none-any.whl"
env -i HOME="$work/home2" PATH="$PATH" uv tool install "$address"
env -i HOME="$work/home2" PATH="$PATH" "$work/home2/.local/bin/steer" --version
```

Then raise the number in the install commands of `README.md` and `docs/index.html`, and in step 1 of this page, in a second pull request. Before the release, that address does not exist. Read the sentences in `docs/` that name the old version, and correct those that are no longer true.

## When something is wrong

Do not move or delete a tag that is published, because other people can have it already. Correct the fault and publish the next number.
