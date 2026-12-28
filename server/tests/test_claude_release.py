"""A new Claude Code is used only if Anthropic signed it (claude_release.py). The download folder is a folder here."""
import hashlib
import json
import shutil
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

from ftccad_server import claude_release, files
from ftccad_server.claude_release import NotGenuine, fetch, latest, remove, signed_by_anthropic
from ftccad_server.download import NotDownloaded

REAL = Path(__file__).parent / "fixtures" / "release"   # of 2.1.358, as downloaded on 2026-12-27
needs_gpgv = pytest.mark.skipif(shutil.which("gpgv") is None, reason="gpgv is not installed")


# ---- the signature, with the real key, manifest and gpgv ----

@needs_gpgv
def test_the_real_manifest_is_signed_with_the_key_we_keep(tmp_path):
    assert signed_by_anthropic(REAL / "manifest.json", REAL / "manifest.json.sig", tmp_path)


@needs_gpgv
def test_a_changed_manifest_is_not(tmp_path):
    changed = tmp_path / "manifest.json"
    changed.write_text((REAL / "manifest.json").read_text().replace("2.1.358", "2.1.359"))
    assert not signed_by_anthropic(changed, REAL / "manifest.json.sig", tmp_path)


@needs_gpgv
def test_a_good_signature_of_another_key_is_not(tmp_path):
    """other-key.sig is a good signature of the same manifest, by a key made for this test."""
    assert not signed_by_anthropic(REAL / "manifest.json", REAL / "other-key.sig", tmp_path)


def test_without_gpgv_nothing_counts_as_signed(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    assert not signed_by_anthropic(REAL / "manifest.json", REAL / "manifest.json.sig", tmp_path)


def test_the_kept_key_is_named_by_the_documentations_fingerprint():
    """code.claude.com/docs/en/setup: 31DD DE24 DDFA B679 F42D  7BD2 BAA9 29FF 1A7E CACE"""
    assert claude_release.KEY_FINGERPRINT == "31DD DE24 DDFA B679 F42D  7BD2 BAA9 29FF 1A7E CACE".replace(" ", "")
    assert claude_release.KEY_FILE.read_text().startswith("-----BEGIN PGP PUBLIC KEY BLOCK-----\n\n")


def test_the_pinned_version_is_the_one_in_the_signed_manifest():
    env = (Path(__file__).resolve().parents[2] / "deploy" / "jetson" / "versions.env").read_text()
    manifest = json.loads((REAL / "manifest.json").read_text())
    if f"\nCLAUDE_VERSION={manifest['version']}\n" in env:   # else the pin has moved on since
        assert f"\nCLAUDE_SHA256={manifest['platforms']['linux-arm64']['checksum']}\n" in env


# ---- the download ----

@pytest.fixture
def releases(tmp_path, monkeypatch):
    """publish(version, ...) puts a release into a folder that stands in for downloads.claude.ai. Its signature is
    the word "signed" and the manifest's SHA-256: only gpgv itself is left out here."""
    folder = tmp_path / "downloads"
    (tmp_path / "work").mkdir()
    (tmp_path / "opt").mkdir()

    def signed(manifest, signature, work):
        return signature.read_text() == "signed " + hashlib.sha256(manifest.read_bytes()).hexdigest()

    monkeypatch.setattr(claude_release, "signed_by_anthropic", signed)

    def publish(version, program=b"#!/bin/sh\n", **changes):
        release = folder / version
        (release / "linux-arm64").mkdir(parents=True)
        (release / "linux-arm64" / "claude").write_bytes(changes.get("sent", program))
        manifest = json.dumps({"version": changes.get("named", version), "platforms": {changes.get("platform", "linux-arm64"): {
            "binary": "claude", "checksum": hashlib.sha256(program).hexdigest(), "size": changes.get("size", len(program))}}})
        (release / "manifest.json").write_text(manifest)
        (release / "manifest.json.sig").write_text(
            changes.get("signature") or "signed " + hashlib.sha256(manifest.encode()).hexdigest())
        (folder / "latest").write_text(version + "\n")

    publish.url = folder.as_uri()
    publish.fetch = lambda version: fetch(version, tmp_path / "opt", tmp_path / "work", folder.as_uri())
    publish.opt, publish.folder, publish.work = tmp_path / "opt", folder, tmp_path / "work"
    return publish


def test_a_genuine_release_is_put_in_a_folder_of_its_own(releases):
    releases("2.1.360", b"#!/bin/sh\necho new\n")
    assert latest(releases.work, releases.url) == "2.1.360"
    program = releases.fetch("2.1.360")
    assert program == releases.opt / "2.1.360" / "claude" and program.read_bytes() == b"#!/bin/sh\necho new\n"
    assert stat.S_IMODE(program.stat().st_mode) == stat.S_IMODE(program.parent.stat().st_mode) == 0o755


@pytest.mark.parametrize("changes, said", [
    ({"signature": "signed by someone else"}, "The manifest of Claude Code 2.1.360 is not signed with Anthropic's key"),
    ({"sent": b"#!/bin/sh\nevil\n"}, "Claude Code 2.1.360 is not the file that its manifest names (SHA-256)"),
    ({"size": 7}, "Claude Code 2.1.360 is not the file that its manifest names (SHA-256)"),
    ({"size": 700}, "Claude Code 2.1.360 is not the file that its manifest names (SHA-256)"),
    ({"size": "large"}, "The manifest of Claude Code 2.1.360 names no file for this computer"),
    ({"named": "2.1.300"}, "The manifest of Claude Code 2.1.360 is that of another version"),
    ({"platform": "win32-x64"}, "The manifest of Claude Code 2.1.360 names no file for this computer"),
])
def test_anything_else_is_not_installed(releases, changes, said):
    releases("2.1.360", **changes)
    with pytest.raises(NotGenuine) as error:
        releases.fetch("2.1.360")
    assert str(error.value) == said
    assert list(releases.opt.iterdir()) == []


def test_a_program_that_waits_already_is_not_downloaded_again(releases):
    releases("2.1.360")
    program = releases.fetch("2.1.360")
    (releases.folder / "2.1.360" / "linux-arm64" / "claude").unlink()
    assert releases.fetch("2.1.360") == program
    program.write_bytes(b"half of it")   # not the manifest's file any more: it is fetched again
    with pytest.raises(NotDownloaded, match="^Claude Code 2.1.360 could not be downloaded"):
        releases.fetch("2.1.360")


def test_a_program_keeps_as_much_room_free_as_the_file_store(releases, monkeypatch):
    releases("2.1.360", b"x" * 1000)
    free = files.MIN_FREE_BYTES + 999
    monkeypatch.setattr(shutil, "disk_usage", lambda path: SimpleNamespace(free=free))
    with pytest.raises(NotDownloaded) as error:
        releases.fetch("2.1.360")
    assert str(error.value) == ("Claude Code 2.1.360 needs 1 MB, and 5 GB of the disk must stay free, so it was "
                                "not downloaded")
    assert list(releases.opt.iterdir()) == [] and not (releases.work / "claude").exists()
    free += 1
    assert releases.fetch("2.1.360").is_file()
    free = 0
    assert releases.fetch("2.1.360").is_file()   # it is here already


@pytest.mark.parametrize("said", ["", "<html>", "2.1", "2.1.360; rm -rf /", "../../etc"])
def test_an_odd_number_of_the_newest_version_is_refused(releases, said):
    releases.folder.mkdir()
    (releases.folder / "latest").write_text(said)
    with pytest.raises(NotGenuine):
        latest(releases.work, releases.url)


def test_without_the_download_server_it_says_so(releases):
    with pytest.raises(NotDownloaded, match="^The number of the newest Claude Code could not be downloaded"):
        latest(releases.work, releases.url)


def test_remove_takes_only_the_program_and_its_folder(releases):
    for version in ("2.1.359", "2.1.360"):
        releases(version)
        releases.fetch(version)
    (releases.opt / "2.1.360" / "notes").write_text("mine")
    for version in ("2.1.359", "2.1.360", "2.1.361", "..", "current"):
        remove(releases.opt, version)
    assert sorted(str(p.relative_to(releases.opt)) for p in releases.opt.rglob("*")) == ["2.1.360", "2.1.360/notes"]
