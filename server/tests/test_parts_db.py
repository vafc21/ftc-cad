"""parts.db: the list of parts, what is known of each, and which files came from where."""
import sqlite3

import pytest

from ftccad_server.parts_db import Kept, PartsDb, backup_parts
from ftccad_server.vendors import GOBILDA, REV, Listed, Page, read_page
from test_vendors import page

T1, T2 = "2026-12-27T10:00:00+00:00", "2027-01-03T10:00:00+00:00"


@pytest.fixture
def db(tmp_path):
    return PartsDb(tmp_path / "parts" / "parts.db")


def slug(name, vendor=GOBILDA, sku=None):
    return Listed(f"{vendor.id}:{name}", f"{vendor.home}/{name}/", name.title(), sku)


def keys(db):
    return sorted(part.key for part in db.parts())


KEPT = Kept("1120-0011-0288.step", "a" * 64, 1234, "https://www.gobilda.com/content/step_files/1120-0011-0288.zip")


def test_a_new_list_replaces_the_old_one_but_keeps_what_was_fetched(db):
    db.replace_list(GOBILDA.id, [slug("a"), slug("b"), slug("c")], T1)
    db.replace_list(REV.id, [slug("rev-31-1595", REV, "REV-31-1595")], T1)
    db.add_files("gobilda:b", [KEPT], T1)
    db.replace_list(GOBILDA.id, [slug("a"), slug("d")], T2)
    assert keys(db) == ["gobilda:a", "gobilda:b", "gobilda:d", "rev:rev-31-1595"]
    assert db.part("gobilda:b").files == [KEPT]
    assert (db.vendor(GOBILDA.id).read_at, db.vendor(REV.id).read_at) == (T2, T1)
    assert db.listed(GOBILDA.id) == 2


def test_what_a_page_said_outlives_the_next_list(db):
    db.replace_list(GOBILDA.id, [slug("a")], T1)
    db.page_read("gobilda:a", Page("The Real Name", "1120-0011-0288"), T1)
    db.replace_list(GOBILDA.id, [slug("a")], T2)
    part = db.part("gobilda:a")
    assert (part.name, part.sku, part.page_at) == ("The Real Name", "1120-0011-0288", T1)


def test_a_page_of_several_parts_makes_each_one_findable(db):
    db.replace_list(REV.id, [slug("DUO-25-metal-sprockets", REV), slug("rev-41-1720", REV, "REV-41-1720")], T1)
    db.page_read("rev:DUO-25-metal-sprockets", read_page(REV, page("rev_sprockets.html")), T1)
    small = db.part("rev:rev-41-1717")
    assert (small.name, small.sku, small.url) == (
        "15 Tooth Metal #25 Sprocket", "REV-41-1717", "https://www.revrobotics.com/DUO-25-metal-sprockets/")
    assert small.steps == ["https://www.revrobotics.com/content/cad/REV-41-1717.STEP"]
    own = db.part("rev:rev-41-1720")    # it has a page of its own too: that stays its address
    assert (own.name, own.url) == ("20 Tooth Metal #25 Sprocket", "https://www.revrobotics.com/rev-41-1720/")
    assert len(db.part("rev:DUO-25-metal-sprockets").steps) == 5
    db.replace_list(REV.id, [slug("rev-41-1720", REV, "REV-41-1720")], T2)   # the page is gone, and its parts
    assert keys(db) == ["rev:rev-41-1720"]


def test_a_part_is_found_by_key_in_any_capitals_or_by_number(db):
    db.replace_list(REV.id, [slug("REV-41-1291", REV, "REV-41-1291")], T1)
    assert db.part("rev:rev-41-1291").key == "rev:REV-41-1291"
    assert db.with_number(REV.id, "REV-41-1291").key == "rev:REV-41-1291"
    assert db.with_number(GOBILDA.id, "REV-41-1291") is None
    assert db.part("rev:nothing") is None


def test_a_file_is_known_by_where_it_came_from(db):
    db.replace_list(GOBILDA.id, [slug("a"), slug("b")], T1)
    db.add_files("gobilda:a", [KEPT], T1)
    assert db.files_from(KEPT.url) == [KEPT]
    db.add_files("gobilda:b", [KEPT], T2)
    assert [part.fetched_at for part in sorted(db.parts(), key=lambda p: p.key)] == [T1, T2]


def test_files_that_are_gone_from_the_store_are_forgotten(db):
    db.replace_list(GOBILDA.id, [slug("a"), slug("b")], T1)
    db.add_files("gobilda:a", [KEPT], T1)
    db.add_files("gobilda:b", [KEPT._replace(sha256="b" * 64, url="https://x/b.zip")], T1)
    db.forget_files(lambda sha256: sha256 == "b" * 64)
    assert (db.part("gobilda:a").files, db.part("gobilda:a").fetched_at) == ([], None)
    assert len(db.part("gobilda:b").files) == 1


def test_pages_to_read_come_one_by_one_and_each_once(db):
    db.replace_list(REV.id, [slug("one", REV), slug("two", REV)], T1)
    db.replace_list(GOBILDA.id, [slug("other")], T1)
    assert db.next_page(REV.id, T1, T1).key == "rev:one"
    db.page_read("rev:one", Page("One", "REV-11-0001"), T1)
    db.page_failed("rev:two", T1)
    assert db.pages_tried(REV.id, T1) == 2
    assert db.next_page(REV.id, T1, T1) is None              # not twice in a night
    assert db.next_page(REV.id, T2, T1).key == "rev:two"     # the one that failed, another night
    assert db.next_page(REV.id, T2, T2).key == "rev:two"
    db.page_read("rev:two", Page("Two", None), T2)
    assert db.next_page(REV.id, T2, T2).key == "rev:one"     # read long ago: once more


@pytest.mark.parametrize("spoil", [
    lambda path: path.write_bytes(b"this is no database, but it is long enough to look at" * 50),
    lambda path: sqlite3.connect(path).executescript("PRAGMA user_version = 99"),
])
def test_a_file_the_server_cannot_read_is_put_aside(tmp_path, spoil):
    """The list can be made again, so nothing about it may keep the server from starting."""
    path = tmp_path / "parts" / "parts.db"
    PartsDb(path).replace_list(GOBILDA.id, [slug("a")], T1)
    spoil(path)
    db = PartsDb(path)
    assert db.parts() == []
    db.replace_list(GOBILDA.id, [slug("a")], T1)
    assert keys(db) == ["gobilda:a"]
    assert len(list(path.parent.glob("parts-unreadable-*.db"))) == 1


def test_the_backup_is_a_copy_and_none_is_made_of_nothing(tmp_path):
    path = tmp_path / "data" / "parts" / "parts.db"
    backup_parts(path, tmp_path / "backups")
    assert not (tmp_path / "backups").exists() and not path.exists()
    db = PartsDb(path)
    for key in ("a", "b"):   # the second backup replaces the first
        db.replace_list(GOBILDA.id, [slug(key)], T1)
        backup_parts(path, tmp_path / "backups")
    copy = tmp_path / "backups" / "parts.db"
    assert copy.stat().st_mode & 0o777 == 0o600
    assert keys(PartsDb(copy)) == ["gobilda:b"]
