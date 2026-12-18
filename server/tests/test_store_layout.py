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
    assert LAYOUT == 2 and user_version(db_path) == LAYOUT
    assert {"shares", "share_books"} <= tables(db_path)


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


# ---- layout 2: FTC CAD's share of each plan and its counts ----

LAYOUT_1_TABLES = ("laptops", "projects", "versions", "drafts", "sessions", "jobs")


def layout_1_file(db_path):
    """A file made with layout 1's SCHEMA, with a row in every table."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(db_path)
    db.executescript(store_module.SCHEMA)
    db.executescript("""
        INSERT INTO laptops VALUES ('l1', 'desk', 'hash', '2026-12-01T10:00:00+00:00', NULL);
        INSERT INTO laptops VALUES ('l2', 'old', 'hash2', '2026-11-01T10:00:00+00:00', '2026-11-02T10:00:00+00:00');
        INSERT INTO projects VALUES ('p1', 'claw', 'subsystem', '2026-12-01T10:00:00+00:00');
        INSERT INTO versions VALUES ('p1', 1, 'print(1)', '2026-12-01T10:00:00+00:00', NULL, NULL);
        INSERT INTO versions VALUES ('p1', 2, 'print(2)', '2026-12-02T10:00:00+00:00', 'l1', 'j1');
        INSERT INTO drafts VALUES ('j2', 'p1', 'print(3)', '2026-12-03T10:00:00+00:00');
        INSERT INTO sessions VALUES ('p1', 'claude-opus-5-5', 's1');
        INSERT INTO jobs VALUES ('j1', 'p1', 'l1', 'done', NULL, 'made it', '{"source": "x"}', 1,
                                 '2026-12-02T09:00:00+00:00');
        INSERT INTO jobs VALUES ('j2', 'p1', 'l1', 'failed', 'stopped by hand', '', NULL, 0,
                                 '2026-12-03T09:00:00+00:00');
        PRAGMA user_version = 1;
    """)
    db.close()


def rows(path) -> dict[str, list[tuple]]:
    with sqlite3.connect(path) as db:
        return {table: db.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall() for table in LAYOUT_1_TABLES}


def test_a_layout_1_database_is_upgraded_to_2_and_keeps_its_data(db_path):
    layout_1_file(db_path)
    before = rows(db_path)
    assert all(before.values())
    store = Store(db_path)
    assert user_version(db_path) == 2 and rows(db_path) == before
    assert {"shares", "share_books"} <= tables(db_path)
    assert store.get_share("claude") == 50 and store.load_book("claude") is None
    assert store.get_version("p1")["source"] == "print(2)"
    store.set_share("codex", 20)
    store.save_book("codex", {"windows": []})
    assert Store(db_path).get_share("codex") == 20 and rows(db_path) == before


def test_a_copy_is_kept_before_the_upgrade_to_layout_2(db_path):
    layout_1_file(db_path)
    before = rows(db_path)
    Store(db_path)
    copies = list(db_path.parent.glob("ftccad-before-layout-2-*.db"))
    assert len(copies) == 1 and stat.S_IMODE(copies[0].stat().st_mode) == 0o600
    assert user_version(copies[0]) == 1 and rows(copies[0]) == before
    assert not {"shares", "share_books"} & tables(copies[0])


def test_the_step_from_layout_1_runs_inside_the_transaction(db_path, monkeypatch):
    layout_1_file(db_path)
    real = store_module.UPGRADES[1]

    def then_fail(db):
        real(db)
        raise sqlite3.OperationalError("power cut")

    monkeypatch.setitem(store_module.UPGRADES, 1, then_fail)
    with pytest.raises(sqlite3.OperationalError):
        Store(db_path)
    assert user_version(db_path) == 1 and not {"shares", "share_books"} & tables(db_path)


def test_the_share_table_refuses_what_the_store_refuses(store, db_path):
    """Also a program that writes to the file by itself cannot leave a share the server can't use."""
    with sqlite3.connect(db_path) as db:
        for bad in ("INSERT INTO shares VALUES ('claude', 101)", "INSERT INTO shares VALUES ('gemini', 40)",
                    "INSERT INTO shares VALUES ('codex', NULL)"):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(bad)
