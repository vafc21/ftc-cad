"""R44: the database says which layout it has; R68: the nightly copy."""
import json
import os
import shutil
import sqlite3
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import ftccad_server.store as store_module
from ftccad_server.store import LAYOUT, LayoutNotKnown, Store, backup_database, read_layout

NOW = datetime(2026, 12, 17, 3, 30, 5, tzinfo=UTC)


def user_version(path) -> int:
    with sqlite3.connect(path) as db:
        return db.execute("PRAGMA user_version").fetchone()[0]


def test_a_new_database_has_the_current_layout(db_path):
    Store(db_path)
    assert LAYOUT == 3 and user_version(db_path) == LAYOUT
    assert {"shares", "share_books", "people", "codes", "wrong_codes", "team_changes"} <= tables(db_path)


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


LAYOUT_1_LAPTOP_COLUMNS = "id, name, key_hash, created_at, removed_at"


def rows(path) -> dict[str, list[tuple]]:
    """Layout 1's columns of layout 1's tables: later layouts add columns to laptops."""
    with sqlite3.connect(path) as db:
        return {table: db.execute(
            f"SELECT {LAYOUT_1_LAPTOP_COLUMNS if table == 'laptops' else '*'} FROM {table} ORDER BY rowid").fetchall()
            for table in LAYOUT_1_TABLES}


def test_a_layout_1_database_is_upgraded_to_2_and_keeps_its_data(db_path):
    layout_1_file(db_path)
    before = rows(db_path)
    assert all(before.values())
    store = Store(db_path)
    assert user_version(db_path) == LAYOUT and rows(db_path) == before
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


# ---- layout 3: people, codes and the team's changes; today's laptops become Vlad's ----

FIXTURES = Path(__file__).parent / "fixtures" / "db"
LAYOUT_2_TABLES = LAYOUT_1_TABLES + ("shares", "share_books")
LAYOUT_3_TABLES = {"people", "codes", "wrong_codes", "team_changes"}
NOTE = ('Every laptop from before is now Vlad\'s (the owner, a mentor, AI on). '
        'To change the name: sudo ftccad-server rename "Vlad" "..."')


def layout_2_copy(tmp_path) -> Path:
    """A copy of the file today's layout-2 server made (tests/make_layout_2_db.py)."""
    path = tmp_path / "data" / "ftccad.db"
    path.parent.mkdir(parents=True)
    shutil.copyfile(FIXTURES / "layout-2.db", path)
    return path


def layout_2_keys() -> dict[str, str]:
    return json.loads((FIXTURES / "layout-2.keys.json").read_text())


def layout_2_rows(path, columns: dict[str, list[str]]) -> dict[str, list[tuple]]:
    with sqlite3.connect(path) as db:
        return {table: db.execute(f"SELECT {', '.join(columns[table])} FROM {table} ORDER BY rowid").fetchall()
                for table in LAYOUT_2_TABLES}


def columns_of(path) -> dict[str, list[str]]:
    with sqlite3.connect(path) as db:
        return {table: [row[1] for row in db.execute(f"PRAGMA table_info({table})")] for table in LAYOUT_2_TABLES}


def test_the_fixture_is_a_layout_2_file_with_data_in_every_table():
    path = FIXTURES / "layout-2.db"
    assert user_version(path) == 2 and not LAYOUT_3_TABLES & tables(path)
    assert all(layout_2_rows(path, columns_of(path)).values())


def test_a_layout_2_database_from_todays_server_is_upgraded_to_3_and_keeps_its_data(tmp_path):
    path = layout_2_copy(tmp_path)
    columns = columns_of(path)
    before = layout_2_rows(path, columns)
    store = Store(path)
    assert user_version(path) == LAYOUT == 3 and LAYOUT_3_TABLES <= tables(path)
    assert layout_2_rows(path, columns) == before
    assert store.get_share("claude") == 40 and store.load_book("claude") == json.loads(before["share_books"][0][1])
    assert {"person_id", "seen_at"} <= set(columns_of(path)["laptops"])


def test_every_laptop_from_before_is_vlads_and_vlad_is_the_owner_mentor_with_the_ai_on(tmp_path):
    path = layout_2_copy(tmp_path)
    Store(path)
    with sqlite3.connect(path) as db:
        people = db.execute("SELECT id, name, name_key, position, ai, is_owner, removed_at FROM people").fetchall()
        assert [row[1:] for row in people] == [("Vlad", "vlad", "mentor", 1, 1, None)]
        vlad = people[0][0]
        laptops = dict(db.execute("SELECT name, person_id FROM laptops").fetchall())
        assert laptops == {"Vlad's laptop": vlad, "Vlad's desktop": vlad, "old": vlad}   # "old" too, for History
        changes = db.execute("SELECT kind, on_jetson, person_id, by_person FROM team_changes").fetchall()
        assert changes == [("update", 1, vlad, None)]


def test_a_key_from_before_the_update_still_works(tmp_path):
    path = layout_2_copy(tmp_path)
    keys = layout_2_keys()
    store = Store(path)
    assert store.laptop_for_key(keys["Vlad's laptop"]) is not None
    assert store.laptop_for_key(keys["Vlad's desktop"]) is not None
    assert store.laptop_for_key(keys["old"]) is None   # removed before the update, and it stays removed


def test_the_upgrade_says_how_to_change_the_name(tmp_path):
    path = layout_2_copy(tmp_path)
    assert Store(path).upgrade_note == NOTE
    assert Store(path).upgrade_note is None


def test_a_new_database_has_no_upgrade_note_and_nobody(db_path):
    assert Store(db_path).upgrade_note is None
    with sqlite3.connect(db_path) as db:
        assert db.execute("SELECT count(*) FROM people").fetchone()[0] == 0


def test_a_layout_2_database_without_laptops_gets_nobody(db_path):
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(db_path)
    db.executescript(store_module.SCHEMA)
    db.executescript(store_module.LAYOUT_2)
    db.executescript("""
        INSERT INTO projects VALUES ('p1', 'claw', 'subsystem', '2026-12-01T10:00:00+00:00');
        INSERT INTO versions VALUES ('p1', 1, 'print(1)', '2026-12-01T10:00:00+00:00', NULL, NULL);
        PRAGMA user_version = 2;
    """)
    db.close()
    store = Store(db_path)
    assert user_version(db_path) == 3 and store.upgrade_note is None
    with sqlite3.connect(db_path) as db:
        assert db.execute("SELECT count(*) FROM people").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM team_changes").fetchone()[0] == 0
    assert store.get_version("p1")["source"] == "print(1)"


def test_a_copy_is_kept_before_the_upgrade_to_layout_3(tmp_path):
    path = layout_2_copy(tmp_path)
    columns = columns_of(path)
    before = layout_2_rows(path, columns)
    Store(path)
    copies = list(path.parent.glob("ftccad-before-layout-3-*.db"))
    assert len(copies) == 1 and stat.S_IMODE(copies[0].stat().st_mode) == 0o600
    assert user_version(copies[0]) == 2 and layout_2_rows(copies[0], columns) == before
    assert not LAYOUT_3_TABLES & tables(copies[0])


def test_the_step_from_layout_2_runs_inside_the_transaction(tmp_path, monkeypatch):
    path = layout_2_copy(tmp_path)
    columns = columns_of(path)
    real = store_module.UPGRADES[2]

    def then_fail(db):
        real(db)
        raise sqlite3.OperationalError("power cut")

    monkeypatch.setitem(store_module.UPGRADES, 2, then_fail)
    with pytest.raises(sqlite3.OperationalError):
        Store(path)
    assert user_version(path) == 2 and not LAYOUT_3_TABLES & tables(path)
    assert columns_of(path) == columns   # the laptops' new columns too


def test_team_changes_are_never_changed_or_deleted(store, db_path):
    with sqlite3.connect(db_path) as db:
        db.execute("INSERT INTO team_changes (at, on_jetson, kind) VALUES ('2026-12-19T10:00:00+00:00', 1, 'update')")
        db.commit()
        with pytest.raises(sqlite3.IntegrityError, match="never changed"):
            db.execute("UPDATE team_changes SET kind='owner'")
        with pytest.raises(sqlite3.IntegrityError, match="never deleted"):
            db.execute("DELETE FROM team_changes")
        assert db.execute("SELECT kind FROM team_changes").fetchall() == [("update",)]


def test_a_laptop_added_now_belongs_to_the_owner(store, db_path):
    """add-laptop keeps working until invites replace it: its laptops are the owner's, Vlad until renamed.
    On a new Jetson the owner starts with the AI off; Vlad switches it on with one command."""
    first = store.laptop_for_key(store.add_laptop("desk"))
    second = store.laptop_for_key(store.add_laptop("shop"))
    with sqlite3.connect(db_path) as db:
        people = db.execute("SELECT id, name, position, ai, is_owner FROM people").fetchall()
        assert [row[1:] for row in people] == [("Vlad", "mentor", 0, 1)]
        owners = db.execute("SELECT person_id FROM laptops WHERE id IN (?,?)", (first, second)).fetchall()
        assert owners == [(people[0][0],), (people[0][0],)]
        changes = db.execute("SELECT kind, on_jetson, person_id, by_person FROM team_changes").fetchall()
        assert changes == [("owner", 1, people[0][0], None)]   # not "update": nothing was updated


def test_a_laptop_added_after_the_upgrade_is_vlads_too(tmp_path):
    path = layout_2_copy(tmp_path)
    store = Store(path)
    laptop = store.laptop_for_key(store.add_laptop("workshop"))
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM people").fetchone()[0] == 1
        assert db.execute("SELECT p.name FROM laptops l JOIN people p ON p.id = l.person_id WHERE l.id=?",
                          (laptop,)).fetchone() == ("Vlad",)
