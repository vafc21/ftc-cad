"""engine/requirements-windows.lock: every package of the bundled engine, with its SHA-256, for the
Python that app/scripts/bundle-engine.ps1 downloads, and that script installs only from it."""
import re
import tomllib
from pathlib import Path

from packaging.requirements import Requirement

ENGINE = Path(__file__).parents[1]
LOCK = ENGINE / "requirements-windows.lock"
BUNDLE = ENGINE.parent / "app" / "scripts" / "bundle-engine.ps1"


def locked() -> dict[str, tuple[str, list[str]]]:
    """name: (version, hashes), as `uv pip compile --generate-hashes` writes them."""
    packages = {}
    for block in re.split(r"\n(?=[A-Za-z0-9])", LOCK.read_text(encoding="utf-8")):
        found = re.match(r"([A-Za-z0-9._-]+)==(\S+) \\\n", block)
        if found:
            packages[found.group(1).lower()] = (found.group(2), re.findall(r"--hash=sha256:([0-9a-f]{64})", block))
    return packages


def test_every_package_is_pinned_with_its_sha256():
    lock = locked()
    lines = [line for line in LOCK.read_text(encoding="utf-8").splitlines()
             if line and not line.startswith((" ", "#", "--"))]
    assert len(lines) == len(lock) > 40
    assert all(hashes for _, hashes in lock.values())
    assert "--only-binary :all:" in LOCK.read_text(encoding="utf-8")   # pip builds nothing it downloads


def test_the_lock_has_what_pyproject_asks_for_and_setuptools_to_build_the_engine():
    project = tomllib.loads((ENGINE / "pyproject.toml").read_text(encoding="utf-8"))
    lock = locked()
    for needed in project["project"]["dependencies"] + project["build-system"]["requires"]:
        requirement = Requirement(needed)
        assert requirement.name.lower() in lock, needed
        assert requirement.specifier.contains(lock[requirement.name.lower()][0]), (needed, lock[requirement.name.lower()])


def test_the_lock_is_for_the_python_that_the_bundle_downloads():
    python = re.search(r"cpython-(3\.\d+\.\d+)%2B\d+-x86_64-pc-windows-msvc", BUNDLE.read_text(encoding="utf-8"))
    header = LOCK.read_text(encoding="utf-8").splitlines()[1]
    assert f"--python-platform x86_64-pc-windows-msvc --python-version {python.group(1)}" in header


def test_the_bundle_installs_only_from_the_lock_with_hashes_required():
    script = BUNDLE.read_text(encoding="utf-8")
    assert "'requirements-windows.lock'" in script
    assert "'--no-deps'" in script and "'--require-hashes'" in script and "'-r', $lock" in script
    # The engine itself: nothing downloaded, built with the locked setuptools.
    assert "'--no-index', '--no-build-isolation', $wheelSource" in script
    assert "'pip', 'check'" in script
