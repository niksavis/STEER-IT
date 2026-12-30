import contextlib
import hashlib
import json
import os
import re
import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path

import uv_build

CORE = Path(".basicly") / "core"
PLACES = {"tracker": CORE / "kit" / "tracker", "hooks": CORE / "hooks"}
CHECKS = ("secret-scan.py", "local_runs.py", "guard_related.py", "guard_shell.py", "guard_rules.json")
BUNDLE = Path("src") / "steer_it" / "bundled"
PACK = BUNDLE.with_name("pack")
MANIFEST = "manifest.json"
LICENSE = "LICENSE"
STAGED = ("pyproject.toml", "README.md", LICENSE)
VERSION = re.compile(r'^KIT_VERSION = "([^"]+)"$', re.MULTILINE)
GENERATED = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo")

get_requires_for_build_wheel = uv_build.get_requires_for_build_wheel
get_requires_for_build_sdist = uv_build.get_requires_for_build_sdist
get_requires_for_build_editable = uv_build.get_requires_for_build_editable
prepare_metadata_for_build_wheel = uv_build.prepare_metadata_for_build_wheel
prepare_metadata_for_build_editable = uv_build.prepare_metadata_for_build_editable
build_editable = uv_build.build_editable


def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
    target = str(Path(wheel_directory).resolve())
    metadata = str(Path(metadata_directory).resolve()) if metadata_directory else None
    with _staged():
        return uv_build.build_wheel(target, config_settings, metadata)


def build_sdist(sdist_directory, config_settings=None):
    target = str(Path(sdist_directory).resolve())
    with _staged():
        return uv_build.build_sdist(target, config_settings)


@contextlib.contextmanager
def _staged() -> Iterator[None]:
    root = Path.cwd()
    with tempfile.TemporaryDirectory(prefix="steer-it-build-") as folder:
        stage = Path(folder)
        for name in STAGED:
            shutil.copy2(root / name, stage / name)
        shutil.copytree(root / "src", stage / "src", ignore=GENERATED)
        if not (stage / PACK / LICENSE).exists():
            shutil.copy2(root / LICENSE, stage / PACK / LICENSE)
        (stage / "scripts").mkdir()
        shutil.copy2(root / "scripts" / Path(__file__).name, stage / "scripts")
        if (root / CORE).is_dir():
            _bundle(root, stage / BUNDLE)
        elif not (stage / BUNDLE / MANIFEST).is_file():
            raise RuntimeError(f"no {CORE} and no {BUNDLE / MANIFEST} here, so the package would hold no tracker; build from the repository or from the source package")
        with contextlib.chdir(stage):
            yield


def _bundle(root: Path, target: Path) -> None:
    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(root / PLACES["tracker"], target / "tracker", ignore=GENERATED)
    (target / "hooks").mkdir()
    for name in CHECKS:
        shutil.copy2(root / PLACES["hooks"] / name, target / "hooks" / name)
    shutil.copy2(root / LICENSE, target / LICENSE)
    found = VERSION.search((target / "tracker" / "pin.py").read_text(encoding="utf-8"))
    if found is None:
        raise RuntimeError(f"{PLACES['tracker'] / 'pin.py'} names no KIT_VERSION")
    files = {path.relative_to(target).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(target.rglob("*")) if path.is_file()}
    (target / MANIFEST).write_text(json.dumps({"basicly": found[1], "files": files}, indent=2) + "\n", encoding="utf-8")
