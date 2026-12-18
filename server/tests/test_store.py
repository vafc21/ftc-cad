import sqlite3
import stat
import threading
import time
import uuid

import pytest

from ftccad_server.share import DEFAULT_SHARE, ShareBook
from ftccad_server.store import Busy, NameInUse, NotFound, Store, VersionConflict


def raw_bytes(db_path):
    """Everything the database wrote to disk, the write-ahead log included."""
    return b"".join(
        p.read_bytes() for p in db_path.parent.glob(db_path.name + "*") if p.is_file()
    )


def test_key_is_not_stored_in_plain_text(store, db_path):
    key = store.add_laptop("desk")
    assert key.encode() not in raw_bytes(db_path)
    assert store.laptop_for_key(key) is not None


def test_keys_are_long_and_different(store):
    keys = {store.add_laptop(f"laptop-{i}") for i in range(5)}
    assert len(keys) == 5
    assert all(len(k) >= 43 for k in keys)


def test_wrong_key_finds_no_laptop(store):
    store.add_laptop("desk")
    assert store.laptop_for_key("nope") is None
    assert store.laptop_for_key("") is None


def test_removed_laptop_is_refused(store):
    key = store.add_laptop("desk")
    assert store.remove_laptop("desk") is True
    assert store.laptop_for_key(key) is None
    assert store.remove_laptop("desk") is False
    assert store.remove_laptop("never-added") is False


def test_active_name_cannot_be_added_twice(store):
    first = store.add_laptop("desk")
    with pytest.raises(NameInUse):
        store.add_laptop("desk")
    assert store.laptop_for_key(first) is not None


def test_blank_name_is_refused(store):
    with pytest.raises(ValueError):
        store.add_laptop("  ")


def test_removed_name_can_be_used_again_with_a_new_id_and_key(store):
    old_key = store.add_laptop("desk")
    old_id = store.laptop_for_key(old_key)
    store.remove_laptop("desk")
    new_key = store.add_laptop("desk")
    new_id = store.laptop_for_key(new_key)
    assert new_key != old_key and new_id != old_id
    assert store.laptop_for_key(old_key) is None


def test_old_versions_keep_their_removed_laptop(store):
    key = store.add_laptop("desk")
    laptop = store.laptop_for_key(key)
    project = store.create_project("arm", "subsystem")
    store.keep_version(project, 1, "# two", laptop, None)
    store.remove_laptop("desk")
    assert store.get_version(project, 2)["laptop_id"] == laptop


def test_new_project_starts_at_version_one_with_the_start_design(store):
    project = store.create_project("arm", "subsystem")
    uuid.UUID(project)  # an id that is safe as a folder name
    v1 = store.get_version(project)
    assert v1["n"] == 1
    assert "start_here" in v1["source"] and "def build" in v1["source"]
    assert v1["laptop_id"] is None and v1["job_id"] is None
    assert store.list_projects() == [
        {"id": project, "name": "arm", "kind": "subsystem", "latest": 1}
    ]


def test_project_kind_must_be_known(store):
    with pytest.raises(ValueError):
        store.create_project("arm", "gadget")
    assert store.list_projects() == []


def test_versions_count_up_and_old_ones_stay(store):
    laptop = store.laptop_for_key(store.add_laptop("desk"))
    project = store.create_project("arm", "robot")
    assert store.keep_version(project, 1, "# two", laptop, None) == 2
    assert store.keep_version(project, 2, "# three", laptop, "job-7") == 3
    assert store.get_version(project)["source"] == "# three"
    assert store.get_version(project, 2)["source"] == "# two"
    assert store.get_version(project, 3)["job_id"] == "job-7"
    assert store.get_version(project, 1)["n"] == 1
    assert store.list_projects()[0]["latest"] == 3


def test_keep_on_old_base_raises_conflict_and_changes_nothing(store):
    laptop = store.laptop_for_key(store.add_laptop("desk"))
    project = store.create_project("arm", "robot")
    store.keep_version(project, 1, "# two", laptop, None)
    with pytest.raises(VersionConflict) as error:
        store.keep_version(project, 1, "# late", laptop, None)
    assert error.value.latest == 2
    assert store.list_projects()[0]["latest"] == 2
    assert store.get_version(project)["source"] == "# two"
    with pytest.raises(NotFound):
        store.get_version(project, 3)


def test_two_threads_keeping_same_base_only_one_wins(store):
    laptop = store.laptop_for_key(store.add_laptop("desk"))
    for round_ in range(40):
        project = store.create_project(f"p{round_}", "subsystem")
        barrier = threading.Barrier(2)
        results = {}

        def keep(who):
            barrier.wait()
            try:
                results[who] = store.keep_version(project, 1, f"# {who}", laptop, None)
            except VersionConflict as conflict:
                results[who] = conflict

        threads = [threading.Thread(target=keep, args=(who,)) for who in ("a", "b")]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        winners = [w for w, r in results.items() if r == 2]
        losers = [r for r in results.values() if isinstance(r, VersionConflict)]
        assert len(winners) == 1 and len(losers) == 1, results
        assert losers[0].latest == 2
        assert store.get_version(project, 2)["source"] == f"# {winners[0]}"
        assert store.list_projects()[-1]["latest"] == 2


def test_a_writer_waits_for_a_busy_database(store, db_path):
    blocker = sqlite3.connect(db_path, isolation_level=None, check_same_thread=False)
    blocker.execute("BEGIN IMMEDIATE")
    started = time.monotonic()
    threading.Timer(0.5, lambda: blocker.execute("COMMIT")).start()
    project = store.create_project("arm", "subsystem")  # must wait, not fail
    assert time.monotonic() - started >= 0.4
    assert store.get_version(project)["n"] == 1


def test_versions_cannot_be_changed_or_deleted_even_with_raw_sql(store, db_path):
    project = store.create_project("arm", "subsystem")
    raw = sqlite3.connect(db_path)
    with pytest.raises(sqlite3.DatabaseError):
        raw.execute("UPDATE versions SET source = 'x'")
    with pytest.raises(sqlite3.DatabaseError):
        raw.execute("DELETE FROM versions")
    raw.close()
    assert "start_here" in store.get_version(project)["source"]


def test_unknown_project_or_version_is_not_found(store):
    project = store.create_project("arm", "subsystem")
    with pytest.raises(NotFound):
        store.get_version("no-such-project")
    with pytest.raises(NotFound):
        store.get_version(project, 9)
    with pytest.raises(NotFound):
        store.keep_version("no-such-project", 1, "x", None, None)
    with pytest.raises(NotFound):
        store.save_draft("job", "no-such-project", "x")
    with pytest.raises(NotFound):
        store.get_session("no-such-project", "m")
    with pytest.raises(NotFound):
        store.set_session("no-such-project", "m", "s")


def test_project_name_with_emoji_round_trips(store, db_path):
    name = "Greifer 🤖 – 机械臂 ✨"
    project = store.create_project(name, "subsystem")
    assert store.list_projects()[0]["name"] == name
    again = Store(db_path)  # a fresh start reads it back from the file
    assert again.list_projects()[0]["name"] == name
    assert again.get_version(project)["n"] == 1


def test_source_with_emoji_round_trips(store):
    laptop = store.laptop_for_key(store.add_laptop("desk"))
    project = store.create_project("arm", "subsystem")
    store.keep_version(project, 1, "# 🔩 Schraube\n", laptop, None)
    assert store.get_version(project)["source"] == "# 🔩 Schraube\n"


def test_draft_is_replaced_not_added(store, db_path):
    project = store.create_project("arm", "subsystem")
    store.save_draft("job-1", project, "# first")
    store.save_draft("job-1", project, "# second")
    raw = sqlite3.connect(db_path)
    rows = raw.execute("SELECT job_id, project_id, source FROM drafts").fetchall()
    raw.close()
    assert rows == [("job-1", project, "# second")]
    assert store.list_projects()[0]["latest"] == 1  # a draft is not a version


def test_session_is_kept_per_project_and_model(store):
    a = store.create_project("a", "subsystem")
    b = store.create_project("b", "subsystem")
    assert store.get_session(a, "claude") is None
    store.set_session(a, "claude", "s1")
    store.set_session(a, "claude", "s2")
    store.set_session(a, "gpt", "g1")
    assert store.get_session(a, "claude") == "s2"
    assert store.get_session(a, "gpt") == "g1"
    assert store.get_session(b, "claude") is None


def test_files_are_for_the_owner_only(store, db_path):
    assert stat.S_IMODE(db_path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(db_path.stat().st_mode) == 0o600
    store.create_project("arm", "subsystem")
    for extra in db_path.parent.glob(db_path.name + "-*"):
        assert stat.S_IMODE(extra.stat().st_mode) == 0o600


def test_data_survives_a_restart(db_path):
    first = Store(db_path)
    key = first.add_laptop("desk")
    project = first.create_project("arm", "robot")
    second = Store(db_path)
    assert second.laptop_for_key(key) is not None
    assert second.get_version(project)["n"] == 1


def test_a_version_cannot_be_replaced_even_with_insert_or_replace(store, db_path):
    project = store.create_project("arm", "subsystem")
    raw = sqlite3.connect(db_path)
    for verb in ("INSERT OR REPLACE", "INSERT OR IGNORE", "INSERT"):
        with pytest.raises(sqlite3.DatabaseError):
            raw.execute(
                f"{verb} INTO versions (project_id, n, source, created_at) VALUES (?,1,'x','now')",
                (project,),
            )
    raw.close()
    assert "start_here" in store.get_version(project)["source"]


def test_a_folder_that_others_can_read_is_locked_down(tmp_path):
    folder = tmp_path / "shared"
    folder.mkdir()
    folder.chmod(0o755)
    Store(folder / "ftccad.db")
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700


def test_a_folder_that_cannot_be_locked_down_stops_with_a_plain_message(tmp_path, monkeypatch):
    folder = tmp_path / "shared"
    folder.mkdir()
    folder.chmod(0o755)

    def refuse(self, mode):
        raise PermissionError("not yours")

    monkeypatch.setattr(type(folder), "chmod", refuse)
    with pytest.raises(OSError, match="other users"):
        Store(folder / "ftccad.db")
    assert not (folder / "ftccad.db").exists()


def test_laptop_names_are_stored_stripped(store):
    key = store.add_laptop("  desk ")
    with pytest.raises(NameInUse):
        store.add_laptop("desk")
    assert store.remove_laptop("desk  ") is True
    assert store.laptop_for_key(key) is None


def test_project_names_are_stored_stripped_and_cannot_be_blank(store):
    store.create_project("  arm \n", "subsystem")
    assert store.list_projects()[0]["name"] == "arm"
    for blank in ("", "   ", "\n"):
        with pytest.raises(ValueError, match="name"):
            store.create_project(blank, "subsystem")
    assert len(store.list_projects()) == 1


def test_a_cleared_session_is_gone_and_the_others_stay(store):
    project = store.create_project("a", "subsystem")
    store.set_session(project, "opus", "s1")
    store.set_session(project, "gpt", "g1")
    store.clear_session(project, "opus")
    assert store.get_session(project, "opus") is None
    assert store.get_session(project, "gpt") == "g1"
    store.clear_session(project, "opus")   # nothing there: fine


@pytest.fixture
def desk(store):
    return store.laptop_for_key(store.add_laptop("desk"))


def new_job(store, project, laptop, state=None, reason=None):
    job = str(uuid.uuid4())
    store.add_job(job, project, laptop)
    if state in ("done", "failed", "stopped"):
        store.end_job(job, state, reason, "", None)
    elif state is not None:
        store.set_job_state(job, state)
    return job


def test_a_job_is_queued_and_changes_state(store, desk):
    project = store.create_project("a", "subsystem")
    job = new_job(store, project, desk)
    assert store.get_job(job) == {
        "id": job, "project_id": project, "laptop_id": desk, "state": "queued", "reason": None}
    store.set_job_state(job, "running")
    assert store.get_job(job)["state"] == "running"
    store.end_job(job, "failed", "The limit is reached.", "", None)
    assert store.get_job(job)["state"] == "failed"
    assert store.get_job(job)["reason"] == "The limit is reached."
    assert store.get_job(str(uuid.uuid4())) is None


def test_jobs_left_unfinished_are_failed(store, desk):
    project = store.create_project("a", "subsystem")
    left = [new_job(store, project, desk, state) for state in (None, "running", "waiting_laptop")]
    ended = [new_job(store, project, desk, "done"), new_job(store, project, desk, "stopped"),
             new_job(store, project, desk, "failed", "Another reason.")]
    store.fail_running_jobs("The server was restarted.")
    for job in left:
        assert store.get_job(job)["state"] == "failed"
        assert store.get_job(job)["reason"] == "The server was restarted."
    assert [store.get_job(job)["state"] for job in ended] == ["done", "stopped", "failed"]
    assert store.get_job(ended[2])["reason"] == "Another reason."


PROPOSAL = {"base_version": 1, "source": "# \u00fc \U0001F916\n", "report": {"sizes": {"w": 60.0}, "parts": []}}


def unseen(store):
    return [result["id"] for result in store.unseen_results()]


def test_a_result_is_kept_whole(store, desk, db_path):
    project = store.create_project("a", "subsystem")
    job = new_job(store, project, desk)
    store.end_job(job, "done", None, "The plate is ready. \u00fc", PROPOSAL)
    assert Store(db_path).unseen_results() == [{
        "id": job, "project_id": project, "laptop_id": desk, "state": "done", "reason": None,
        "text": "The plate is ready. \u00fc", "proposal": PROPOSAL}]
    other = new_job(store, store.create_project("b", "subsystem"), desk)
    store.end_job(other, "failed", "The limit is reached.", "", None)
    result = store.unseen_results()[1]
    assert (result["id"], result["state"], result["reason"], result["text"], result["proposal"]) == (
        other, "failed", "The limit is reached.", "", None)


def test_only_the_newest_result_of_each_project_and_laptop_counts(store, desk):
    a, b = store.create_project("a", "subsystem"), store.create_project("b", "subsystem")
    other = store.laptop_for_key(store.add_laptop("other"))
    new_job(store, a, desk, "done")
    in_b = new_job(store, b, desk, "done")
    newest = new_job(store, a, desk, "done")
    theirs = new_job(store, a, other, "done")   # says nothing to the first laptop
    assert unseen(store) == [in_b, newest, theirs]
    store.remove_laptop("other")
    assert unseen(store) == [in_b, newest]


def test_a_dismissed_result_is_gone_and_no_older_one_takes_its_place(store, desk):
    project = store.create_project("a", "subsystem")
    other = store.laptop_for_key(store.add_laptop("other"))
    new_job(store, project, desk, "done")
    newest = new_job(store, project, desk, "done")
    store.dismiss_job(newest, other)   # not its laptop
    store.dismiss_job(str(uuid.uuid4()), desk)
    assert unseen(store) == [newest]
    store.dismiss_job(newest, desk)
    assert unseen(store) == []


def test_keeping_a_version_can_dismiss_its_job_in_the_same_step(store, desk):
    project = store.create_project("a", "subsystem")
    job = new_job(store, project, desk, "running")   # its end could not be saved
    with pytest.raises(VersionConflict):
        store.keep_version(project, 2, "x", desk, job, dismiss_job=True)
    store.keep_version(project, 1, "x", desk, job)
    store.fail_running_jobs("Restarted.")
    assert unseen(store) == [job]   # not asked to
    store.keep_version(project, 2, "x", desk, job, dismiss_job=True)
    assert unseen(store) == []


def test_broken_characters_are_cleaned_in_every_text(store, db_path):
    bad, good = "a \ud83d b", "a \ufffd b"
    laptop = store.laptop_for_key(store.add_laptop(bad))
    project = store.create_project(bad, "subsystem")
    assert store.list_projects()[0]["name"] == good
    job = new_job(store, project, laptop)
    store.end_job(job, "failed", bad, bad, {"base_version": 1, "source": bad, "report": {bad: [bad]}})
    [result] = store.unseen_results()
    assert (result["reason"], result["text"]) == (good, good)
    assert result["proposal"] == {"base_version": 1, "source": good, "report": {good: [good]}}
    store.keep_version(project, 1, bad, laptop, job)
    assert store.get_version(project)["source"] == good
    store.save_draft(job, project, bad)
    with sqlite3.connect(db_path) as db:
        assert db.execute("SELECT source FROM drafts").fetchone() == (good,)
    db.close()
    assert store.remove_laptop(bad) is True


def test_a_busy_database_is_an_error_of_its_own_after_the_wait(db_path):
    store = Store(db_path, busy_timeout_s=0.05)
    project = store.create_project("arm", "subsystem")
    blocker = sqlite3.connect(db_path, isolation_level=None)
    blocker.execute("BEGIN IMMEDIATE")
    with pytest.raises(Busy, match="^database is locked$"):
        store.create_project("claw", "subsystem")
    assert store.get_version(project)["n"] == 1   # reading goes on
    blocker.execute("ROLLBACK")
    blocker.close()
    store.create_project("claw", "subsystem")


def test_other_database_errors_are_not_called_busy(store):
    with pytest.raises(sqlite3.OperationalError) as error, store._tx() as db:
        db.execute("SELECT * FROM nothing")
    assert not isinstance(error.value, Busy)


def test_a_laptop_is_known_until_it_is_removed(store, desk):
    assert store.has_laptop(desk) is True
    assert store.has_laptop(str(uuid.uuid4())) is False
    store.remove_laptop("desk")
    assert store.has_laptop(desk) is False


# ---- FTC CAD's share of each plan and its counts (layout 2) ----

def test_the_share_is_50_until_it_is_set(store):
    assert store.get_share("claude") == store.get_share("codex") == DEFAULT_SHARE == 50
    store.set_share("claude", 30)
    assert store.get_share("claude") == 30 and store.get_share("codex") == 50
    store.set_share("claude", 0)
    store.set_share("codex", 100)
    assert store.get_share("claude") == 0 and store.get_share("codex") == 100


@pytest.mark.parametrize("cli, percent", [
    ("claude", -1), ("claude", 101), ("claude", 50.5), ("claude", True), ("claude", "40"), ("gemini", 40),
])
def test_a_share_outside_0_to_100_is_refused_and_changes_nothing(store, cli, percent):
    store.set_share("claude", 30)
    with pytest.raises(ValueError):
        store.set_share(cli, percent)
    assert store.get_share("claude") == 30 and store.get_share("codex") == 50


def test_a_share_of_another_cli_is_refused_when_it_is_read(store):
    with pytest.raises(ValueError):
        store.get_share("gemini")


def test_a_saved_book_comes_back(store):
    assert store.load_book("claude") is None
    book = {"windows": [{"window": "week", "model": None, "used": 12.5, "last": 40.0,
                         "resets_at": "2026-12-21T09:00:00+00:00"},
                        {"window": "week", "model": "claude-opus-5-5", "used": 0, "last": 3,
                         "resets_at": None}],
            "last_reading": {"at": "2026-12-18T10:00:00+00:00", "idle": False},
            "something_new": ["kept as it is", "\u00e9t\u00e9 \U0001f600"]}
    store.save_book("claude", book)
    assert store.load_book("claude") == book and store.load_book("codex") is None
    newer = ShareBook().saved()
    store.save_book("claude", newer)
    assert store.load_book("claude") == newer


def test_a_book_and_its_time_are_in_the_database(store, db_path):
    store.save_book("codex", {"windows": []})
    with sqlite3.connect(db_path) as db:
        cli, book, updated_at = db.execute("SELECT cli, book, updated_at FROM share_books").fetchone()
    assert cli == "codex" and book == '{"windows": []}' and updated_at.endswith("+00:00")
