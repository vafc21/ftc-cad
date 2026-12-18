"""R44: the database says which layout it has; R68: the nightly copy."""
import os
import sqlite3
import stat
from datetime import UTC, datetime, timedelta

import pytest

import ftccad_server.store as store_module
from ftccad_server.store import LAYOUT, LayoutNotKnown, Store, backup_database, read_layout

NOW = datetime(2026, 12, 17, 3, 30, 5, tzinfo=UTC)


def user_version(path) -> int:
    with sqlite3.connect(path) as db:
        return db.execute("PRAGMA user_version").fetchone()[0]


def test_a_new_database_has_the_current_layout(db_path):
    Store(db_path)
    assert LAYOUT >= 1 and user_version(db_path) == LAYOUT


def test_a_database_from_before_layouts_were_numbered_is_upgraded_and_keeps_its_data(db_path):
    store = Store(db_path)
    project = store.create_project("claw", "subsystem")
    with sqlite3.connect(db_path) as db:
        db.execute("PRAGMA user_version = 0")
    store = Store(db_path)
    assert user_version(db_path) == LAYOUT
    assert store.get_version(project)["n"] == 1


@pytest.mark.parametrize("number, words", [(LAYOUT + 1, "newer"), (-3, "not known")])
def test_a_newer_or_unknown_layout_is_refused_plainly_and_left_alone(db_path, number, words):
    store = Store(db_path)
    store.create_project("claw", "subsystem")
    with sqlite3.connect(db_path) as db:
        db.execute(f"PRAGMA user_version = {number}")
    with pytest.raises(LayoutNotKnown) as refused:
        Store(db_path)
    assert words in str(refused.value) and str(db_path) in str(refused.value)
    assert user_version(db_path) == number


def test_the_layout_can_be_read_without_changing_anything(db_path, tmp_path):
    assert read_layout(tmp_path / "none.db") is None
    assert not (tmp_path / "none.db").exists()
    Store(db_path)
    before = db_path.read_bytes()
    assert read_layout(db_path) == LAYOUT
    assert db_path.read_bytes() == before


# ---- the nightly copy ----

def test_a_backup_is_a_whole_checked_copy_with_a_dated_name(store, db_path, tmp_path):
    project = store.create_project("claw", "subsystem")
    store.keep_version(project, 1, "print('v2')", store.laptop_for_key(store.add_laptop("desk")), None)
    folder = tmp_path / "backups"
    copy = store.backup(folder, NOW)
    assert copy == folder / "ftccad-20261217-033005.db"
    assert stat.S_IMODE(copy.stat().st_mode) == 0o600 and stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert sorted(p.name for p in folder.iterdir()) == [copy.name]   # no half copy is left
    with sqlite3.connect(copy) as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert Store(copy).get_version(project)["source"] == "print('v2')"   # also what was only in the WAL


def test_only_the_last_14_backups_are_kept(store, tmp_path):
    folder = tmp_path / "backups"
    folder.mkdir()
    (folder / "notes.txt").write_text("not ours")
    copies = [store.backup(folder, NOW + timedelta(days=day)) for day in range(16)]
    left = sorted(p.name for p in folder.iterdir())
    assert left == sorted([c.name for c in copies[2:]] + ["notes.txt"])


def test_a_second_backup_in_the_same_second_does_not_replace_the_first(store, tmp_path):
    first = store.backup(tmp_path / "b", NOW)
    second = store.backup(tmp_path / "b", NOW)
    assert first != second and first.exists() and second.exists()


# ---- fix round 1, item 8 ----

def tables(path) -> set[str]:
    with sqlite3.connect(path) as db:
        return {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def old_file(db_path):
    """A file from before layouts were numbered, with a project in it."""
    project = Store(db_path).create_project("claw", "subsystem")
    with sqlite3.connect(db_path) as db:
        db.execute("PRAGMA user_version = 0")
    return project


def test_an_upgrade_step_and_its_number_are_one_transaction(db_path, monkeypatch):
    old_file(db_path)

    def half_done(db):
        db.execute("CREATE TABLE half_done (x)")
        raise sqlite3.OperationalError("the disk is full")

    monkeypatch.setitem(store_module.UPGRADES, 0, half_done)
    with pytest.raises(sqlite3.OperationalError):
        Store(db_path)
    assert user_version(db_path) == 0 and "half_done" not in tables(db_path)


def test_the_step_from_layout_0_runs_inside_the_transaction(db_path, monkeypatch):
    """It must not commit by itself (executescript would), or a failure after it could not be undone."""
    old_file(db_path)
    with sqlite3.connect(db_path) as db:
        db.execute("DROP TABLE drafts")
    real = store_module.UPGRADES[0]

    def then_fail(db):
        real(db)
        raise sqlite3.OperationalError("power cut")

    monkeypatch.setitem(store_module.UPGRADES, 0, then_fail)
    with pytest.raises(sqlite3.OperationalError):
        Store(db_path)
    assert "drafts" not in tables(db_path) and user_version(db_path) == 0


def test_a_copy_is_kept_before_an_upgrade(db_path):
    project = old_file(db_path)
    Store(db_path)
    copies = list(db_path.parent.glob("ftccad-before-layout-1-*.db"))
    assert len(copies) == 1 and stat.S_IMODE(copies[0].stat().st_mode) == 0o600
    assert user_version(copies[0]) == 0
    with sqlite3.connect(copies[0]) as db:
        assert db.execute("SELECT id FROM projects").fetchall() == [(project,)]


def test_a_new_file_gets_no_copy(db_path):
    Store(db_path)
    Store(db_path)
    assert list(db_path.parent.glob("ftccad-before-*")) == []


def test_the_nightly_backup_never_upgrades(db_path, tmp_path):
    old_file(db_path)
    with pytest.raises(LayoutNotKnown) as refused:
        backup_database(db_path, tmp_path / "b", NOW)
    assert "start the server" in str(refused.value).lower()
    assert user_version(db_path) == 0 and not (tmp_path / "b").exists()


def test_the_nightly_backup_of_a_current_file(store, db_path, tmp_path):
    copy = backup_database(db_path, tmp_path / "b", NOW)
    assert copy.name == "ftccad-20261217-033005.db" and user_version(copy) == LAYOUT
