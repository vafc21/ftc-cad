"""The store keeps people, codes and joins, and enforces every rule of the team (spec 4 and 5)."""
import hashlib
import re
import secrets
import sqlite3
import threading
from datetime import UTC, datetime, timedelta

import pytest

from ftccad_server import people
from ftccad_server.store import JETSON, Caller, Store, TeamRefused

NOW = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
HERE = "100.64.0.7"
THERE = "100.64.0.8"
WRONG = "This code isn't right. Check it, or ask a mentor for a new one."
CANCELLED = "This code was cancelled. Ask a mentor for a new one."
NOT_MENTOR = "Only mentors can change the team. Your position: Builder."
OWNER = "The owner is changed on the Jetson."


def new_key() -> tuple[str, str]:
    key = secrets.token_hex(32)
    return key, hashlib.sha256(key.encode()).hexdigest()


def join(store, code, laptop="", address=HERE, now=NOW, old_key=None) -> tuple[str, Caller]:
    key, key_hash = new_key()
    return key, store.join(code, laptop, key_hash, old_key, address, now)


def member(store, name, position, by=JETSON, laptop="") -> tuple[str, Caller]:
    """Invited and joined; the Caller as the app would get it for that laptop."""
    key, joined = join(store, store.invite(name, position, by, NOW).code, laptop)
    return key, store.caller(joined.laptop_id)


def another_laptop(store, caller, by=JETSON, laptop="") -> tuple[str, Caller]:
    key, joined = join(store, store.new_laptop_code(caller.person_id, by, NOW).code, laptop)
    return key, store.caller(joined.laptop_id)


def make_team(store):
    """Vlad, the owner (the first mentor invited on the Jetson); Ms. Rivera, a mentor; Sam Lee, a builder."""
    _, vlad = member(store, "Vlad", "mentor")
    _, rivera = member(store, "Ms. Rivera", "mentor")
    _, sam = member(store, "Sam Lee", "builder")
    return vlad, rivera, sam


def refused(problem, call, *args) -> TeamRefused:
    with pytest.raises(TeamRefused) as info:
        call(*args)
    assert info.value.problem == problem, str(info.value)
    return info.value


def person(store, person_id) -> dict | None:
    return next((p for p in store.team(NOW) if p["id"] == person_id), None)


def mentors(store) -> list[str]:
    return [p["name"] for p in store.team(NOW) if p["position"] == "mentor"]


# codes


def test_an_invite_makes_a_person_and_a_code_that_is_stored_only_as_its_hash(store, db_path):
    new = store.invite("Sam Lee", "builder", JETSON, NOW)
    assert re.fullmatch(r"[0-9A-HJKMNP-TV-Z]{4}-[0-9A-HJKMNP-TV-Z]{4}-[0-9A-HJKMNP-TV-Z]{4}", new.code)
    assert (new.name, new.position, new.expires_at) == ("Sam Lee", "builder", "2026-12-20T10:00:00+00:00")
    plain = new.code.replace("-", "")
    with sqlite3.connect(db_path) as db:
        for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            for row in db.execute(f"SELECT * FROM {table}"):
                assert not any(plain in str(value) or new.code in str(value) for value in row), table
        assert db.execute("SELECT hash, person_id, for_new_person FROM codes").fetchall() == [
            (people.code_hash(plain), new.person_id, 1)]
        assert db.execute("SELECT name, name_key, position, ai, is_owner FROM people").fetchall() == [
            ("Sam Lee", "sam lee", "builder", 0, 0)]


def test_check_says_whose_code_it_is_and_uses_nothing_up(store):
    new = store.invite("Sam Lee", "builder", JETSON, NOW)
    assert store.check_code(new.code, HERE, NOW) == ("Sam Lee", "builder")
    assert store.check_code(new.code.lower().replace("-", " "), HERE, NOW) == ("Sam Lee", "builder")
    _, caller = join(store, new.code)
    assert caller.name == "Sam Lee"


def test_join_ties_the_sent_hash_to_the_person_with_the_invites_position(store):
    new = store.invite("Sam Lee", "builder", JETSON, NOW)
    key, key_hash = new_key()
    caller = store.join(new.code, "Sam's PC", key_hash, None, HERE, NOW)
    assert store.caller_for_key(key) == caller == store.caller(caller.laptop_id)
    assert (caller.person_id, caller.name, caller.position, caller.ai, caller.is_owner, caller.laptop_name) == (
        new.person_id, "Sam Lee", "builder", False, False, "Sam's PC")
    assert store.laptop_for_key(key) == caller.laptop_id
    assert store.caller_for_key(key_hash) is None   # the hash itself is not a key
    assert store.key_was_removed(key) is False


def test_a_code_works_once(store):
    new = store.invite("Sam Lee", "builder", JETSON, NOW)
    join(store, new.code)
    for call, args in ((store.join, (new.code, "", new_key()[1], None, HERE, NOW)),
                       (store.check_code, (new.code, HERE, NOW))):
        assert str(refused("used", call, *args)) == "This code was already used."


def test_a_join_sent_again_gets_the_same_answer_and_one_laptop(store, db_path):
    new = store.invite("Sam Lee", "builder", JETSON, NOW)
    key, key_hash = new_key()
    first = store.join(new.code, "Sam's PC", key_hash, None, HERE, NOW)
    again = store.join(new.code, "Sam's PC", key_hash, None, HERE, NOW + timedelta(minutes=1))
    assert again == first == store.caller_for_key(key)
    with sqlite3.connect(db_path) as db:
        assert db.execute("SELECT count(*) FROM laptops").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM team_changes WHERE kind='join'").fetchone()[0] == 1


def test_a_code_runs_out_after_24_hours(store):
    new = store.invite("Sam Lee", "builder", JETSON, NOW)
    assert store.check_code(new.code, HERE, NOW + timedelta(hours=24, seconds=-1)) == ("Sam Lee", "builder")
    later = NOW + timedelta(hours=24)
    expires = datetime.fromisoformat(new.expires_at)
    for call, args in ((store.check_code, (new.code, HERE, later)),
                       (store.join, (new.code, "", new_key()[1], None, HERE, later))):
        error = refused("ran_out", call, *args)
        assert error.at == new.expires_at
        assert str(error) == f"This code ran out on {people.day_time(expires, later.astimezone())}. Ask for a new one."
    assert next(p for p in store.team(later) if p["id"] == new.person_id)["ran_out"] is True
    assert person(store, new.person_id)["ran_out"] is False


def test_a_cancelled_code_and_one_whose_maker_was_removed_give_no_key(store, db_path):
    vlad, rivera, sam = make_team(store)
    ana = store.invite("Ana Cruz", "lead", rivera, NOW)
    store.cancel_code(ana.person_id, rivera, NOW)
    zoe = store.invite("Zoe", "builder", rivera, NOW)
    store.remove_laptop_by_id(rivera.laptop_id, JETSON)
    for new in (ana, zoe):
        assert str(refused("cancelled", store.check_code, new.code, HERE, NOW)) == CANCELLED
        assert str(refused("cancelled", store.join, new.code, "", new_key()[1], None, HERE, NOW)) == CANCELLED
    with sqlite3.connect(db_path) as db:
        assert db.execute("SELECT count(*) FROM laptops WHERE person_id IN (?,?)",
                          (ana.person_id, zoe.person_id)).fetchone()[0] == 0


# wrong codes


def test_five_wrong_codes_make_an_address_wait_and_a_restart_does_not_reset_it(db_path):
    store = Store(db_path)
    right = store.invite("Sam Lee", "builder", JETSON, NOW).code
    for minute, typed in enumerate(("AAAA-AAAA-AAAA", "nope", "ZZZZ-ZZZZ-ZZZZ", "", "1234-5678-9ABC")):
        at = NOW + timedelta(minutes=minute)
        call = store.check_code if minute % 2 else (lambda t, a, n: store.join(t, "", new_key()[1], None, a, n))
        assert str(refused("wrong", call, typed, HERE, at)) == WRONG
    until = NOW + timedelta(minutes=10)
    after_restart = Store(db_path)
    error = refused("too_many", after_restart.check_code, right, HERE, NOW + timedelta(minutes=5))
    assert error.at == until.isoformat()
    assert str(error) == f"Too many wrong codes from this laptop. Try again at {until.astimezone():%H:%M}."
    refused("too_many", after_restart.join, right, "", new_key()[1], None, HERE, NOW + timedelta(minutes=9))
    assert after_restart.check_code(right, HERE, until) == ("Sam Lee", "builder")   # the first try is 10 minutes old


def test_a_right_code_from_another_address_works_while_one_waits(store):
    right = store.invite("Sam Lee", "builder", JETSON, NOW).code
    for _ in range(5):
        refused("wrong", store.check_code, "AAAA-AAAA-AAAA", HERE, NOW)
    refused("too_many", store.check_code, right, HERE, NOW)
    _, caller = join(store, right, address=THERE)
    assert caller.name == "Sam Lee"


def test_used_and_ran_out_codes_are_not_counted_as_wrong(store, db_path):
    used = store.invite("Sam Lee", "builder", JETSON, NOW).code
    join(store, used)
    old = store.invite("Old", "builder", JETSON, NOW - timedelta(hours=25)).code
    cancelled = store.invite("Ana Cruz", "builder", JETSON, NOW)
    store.cancel_code(cancelled.person_id, JETSON, NOW)
    for _ in range(6):
        refused("used", store.check_code, used, HERE, NOW)
        refused("ran_out", store.check_code, old, HERE, NOW)
        refused("cancelled", store.check_code, cancelled.code, HERE, NOW)
    with sqlite3.connect(db_path) as db:
        assert db.execute("SELECT count(*) FROM wrong_codes").fetchone()[0] == 0
    right = store.invite("Zoe", "builder", JETSON, NOW).code
    assert store.check_code(right, HERE, NOW) == ("Zoe", "builder")


# laptops


def test_the_sixth_laptop_is_refused_when_the_code_is_used(store):
    _, sam = member(store, "Sam Lee", "builder")
    for _ in range(4):
        another_laptop(store, sam)
    sixth = store.new_laptop_code(sam.person_id, JETSON, NOW).code   # making the code is fine
    error = refused("full", store.join, sixth, "", new_key()[1], None, HERE, NOW)
    assert str(error) == "Sam Lee has 5 laptops, the most. Remove one first."
    assert len(person(store, sam.person_id)["laptops"]) == 5
    store.remove_laptop_by_id(sam.laptop_id, sam)
    _, caller = join(store, sixth)   # the refused join did not use the code up
    assert caller.person_id == sam.person_id


def test_joining_again_with_the_old_key_removes_the_old_laptop_in_the_same_step(store):
    old_key, sam = member(store, "Sam Lee", "builder", laptop="Sam's PC")
    ana = store.invite("Ana Cruz", "lead", JETSON, NOW)
    key, caller = join(store, ana.code, laptop="Sam's PC", old_key=old_key)
    assert store.caller_for_key(old_key) is None and store.key_was_removed(old_key)
    assert store.caller_for_key(key) == caller
    assert (caller.name, caller.laptop_name) == ("Ana Cruz", "Sam's PC")   # the old one's name is free in the same step
    assert person(store, sam.person_id)["laptops"] == []


def test_a_full_person_can_join_again_with_the_old_key(store):
    old_key, sam = member(store, "Sam Lee", "builder")
    for _ in range(4):
        another_laptop(store, sam)
    key, caller = join(store, store.new_laptop_code(sam.person_id, JETSON, NOW).code, old_key=old_key)
    assert caller.person_id == sam.person_id and store.caller_for_key(old_key) is None
    assert len(person(store, sam.person_id)["laptops"]) == 5


def test_laptop_names_clash_with_a_number(store):
    _, sam = member(store, "Sam", "builder", laptop="Sam's laptop")
    _, ana = member(store, "Ana", "builder", laptop="  Sam's laptop ")
    assert (sam.laptop_name, ana.laptop_name) == ("Sam's laptop", "Sam's laptop 2")
    _, lee = member(store, "Lee", "builder")
    _, lee2 = another_laptop(store, lee, laptop="   ")
    assert (lee.laptop_name, lee2.laptop_name) == ("Lee's laptop", "Lee's laptop 2")


def test_a_join_with_a_key_that_cant_be_used_is_refused_and_uses_nothing_up(store):
    new = store.invite("Sam Lee", "builder", JETSON, NOW)
    for bad in ("", "abc", "A" * 64, "g" * 64, new_key()[1] + "0"):
        error = refused("key", store.join, new.code, "", bad, None, HERE, NOW)
        assert str(error) == "This laptop's key can't be used. Try again."
    assert store.check_code(new.code, HERE, NOW) == ("Sam Lee", "builder")


def test_a_key_hash_that_another_laptop_has_is_refused(store):
    first = store.invite("Sam Lee", "builder", JETSON, NOW)
    second = store.invite("Ana Cruz", "builder", JETSON, NOW)
    _, key_hash = new_key()
    store.join(first.code, "", key_hash, None, HERE, NOW)
    refused("key", store.join, second.code, "", key_hash, None, HERE, NOW)
    assert store.check_code(second.code, HERE, NOW) == ("Ana Cruz", "builder")


# names


def test_names_clash_ignoring_capitals_spaces_and_unicode_case(store):
    vlad, rivera, sam = make_team(store)
    store.invite("Sam", "builder", JETSON, NOW)
    store.invite("ZOË", "builder", JETSON, NOW)
    store.invite("Straße", "builder", JETSON, NOW)
    for typed, shown, by in ((" sam ", "sam", JETSON), ("SAM", "SAM", rivera), ("zoë", "zoë", rivera),
                             ("STRASSE", "STRASSE", JETSON)):
        error = refused("name", store.invite, typed, "builder", by, NOW)
        assert str(error) == f"There is already a {shown} on the team. Add a last name or an initial."
    error = refused("name", store.rename, sam.person_id, " ms. rivera", rivera)
    assert str(error) == "There is already a ms. rivera on the team. Add a last name or an initial."
    store.rename(sam.person_id, "SAM LEE", rivera)   # their own name in other capitals is fine
    assert person(store, sam.person_id)["name"] == "SAM LEE"
    assert store.person_named("sam lee")["id"] == sam.person_id
    for empty in ("", "   "):
        assert str(refused("name", store.invite, empty, "builder", JETSON, NOW)) == "Type a name."
    assert str(refused("name", store.invite, "x" * 41, "builder", JETSON, NOW)) == "Use at most 40 characters for a name."


def test_a_zero_width_or_differently_composed_copy_of_a_name_is_the_same_name(store):
    vlad, rivera, sam = make_team(store)
    store.invite("Zoë", "builder", JETSON, NOW)
    for typed in ("Vla\u200bd", "\u200dVlad\u200d", "Sam\u00a0Lee", "Sam  Lee", "Sam\tLee", "Zoe\u0308", "Z\u00ad\u200coë"):
        refused("name", store.invite, typed, "builder", rivera, NOW)
    assert store.person_named("Vla\u200bd")["id"] == vlad.person_id
    assert store.person_named("Zoe\u0308")["name"] == "Zoë"
    refused("name", store.rename, sam.person_id, "Ms.\u200b Rivera", rivera)


def test_control_and_format_characters_are_dropped_from_names_and_laptop_names(store):
    vlad, rivera, sam = make_team(store)
    made = store.invite("Ana\x1b[31m\u200d Cruz\x07\n", "builder", rivera, NOW)
    assert made.name == "Ana[31m Cruz"
    _, joined = join(store, made.code, "desk\x1b[2J\x1b[H\r\nVlad\u202e   mentor")
    assert joined.laptop_name == "desk[2J[H Vlad mentor"
    store.rename(made.person_id, "Ana\ufeff Cruz", rivera)   # a byte-order mark too
    assert person(store, made.person_id)["name"] == "Ana Cruz"
    # A laptop name of only such characters gets the usual name.
    _, other = join(store, store.new_laptop_code(made.person_id, rivera, NOW).code, "\x1b\u200b\n")
    assert other.laptop_name == "Ana Cruz's laptop"
    assert store.remove_laptop("desk\x1b[2J[H  Vlad mentor")


def test_a_removed_persons_name_can_be_used_again(store):
    vlad, rivera, sam = make_team(store)
    store.remove_person(sam.person_id, rivera)
    assert store.person_named("Sam Lee") is None
    again = store.invite("sam lee", "builder", rivera, NOW)
    assert again.person_id != sam.person_id
    assert store.person_named("SAM LEE")["id"] == again.person_id


# rights


def test_only_mentors_change_the_team_from_the_app(store):
    vlad, rivera, sam = make_team(store)
    _, ana = member(store, "Ana Cruz", "lead")
    for caller, position in ((sam, "Builder"), (ana, "Mechanical lead")):
        sentence = f"Only mentors can change the team. Your position: {position}."
        for call, args in ((store.invite, ("Zoe", "builder", caller, NOW)),
                           (store.set_position, (rivera.person_id, "builder", caller)),
                           (store.rename, (rivera.person_id, "R", caller)),
                           (store.set_ai, (rivera.person_id, False, caller)),
                           (store.remove_person, (rivera.person_id, caller)),
                           (store.remove_laptop_by_id, (rivera.laptop_id, caller)),
                           (store.new_laptop_code, (rivera.person_id, caller, NOW)),
                           (store.cancel_code, (rivera.person_id, caller))):
            assert str(refused("rights", call, *args)) == sentence, call
    assert store.caller(rivera.laptop_id) == rivera


def test_a_position_is_checked_when_the_change_is_made_not_when_the_laptop_said_hello(store):
    vlad, rivera, sam = make_team(store)
    store.set_position(rivera.person_id, "builder", JETSON)
    assert str(refused("rights", store.set_position, sam.person_id, "mentor", rivera)) == NOT_MENTOR
    store.remove_laptop_by_id(vlad.laptop_id, JETSON)
    error = refused("rights", store.set_position, sam.person_id, "mentor", vlad)
    assert str(error) == "This laptop was removed from the team. Ask a mentor for a new code."


def test_a_mentor_cannot_make_a_code_for_the_owner_or_for_someone_whose_ai_is_on(store):
    vlad, rivera, sam = make_team(store)
    assert str(refused("owner", store.new_laptop_code, vlad.person_id, rivera, NOW)) == OWNER
    store.set_ai(sam.person_id, True, JETSON)
    error = refused("rights", store.new_laptop_code, sam.person_id, rivera, NOW)
    assert str(error) == "Only Sam Lee or the Jetson can make a code for another laptop of Sam Lee."
    assert store.new_laptop_code(sam.person_id, JETSON, NOW).person_id == sam.person_id
    assert store.new_laptop_code(vlad.person_id, JETSON, NOW).person_id == vlad.person_id
    store.set_ai(sam.person_id, False, rivera)
    assert store.new_laptop_code(sam.person_id, rivera, NOW).person_id == sam.person_id


def test_a_person_can_make_and_cancel_a_code_for_their_own_next_laptop(store):
    vlad, rivera, sam = make_team(store)
    _, kim = member(store, "Kim", "builder")
    store.set_position(kim.person_id, "none", JETSON)
    store.set_ai(sam.person_id, True, JETSON)
    for caller in (store.caller(kim.laptop_id), store.caller(sam.laptop_id), vlad):
        cancelled = store.new_laptop_code(caller.person_id, caller, NOW)
        store.cancel_code(caller.person_id, caller, NOW)
        refused("cancelled", store.check_code, cancelled.code, HERE, NOW)
        new = store.new_laptop_code(caller.person_id, caller, NOW)
        assert (new.name, new.position) == (caller.name, caller.position)
        _, second = join(store, new.code)
        assert (second.person_id, second.position, second.ai) == (caller.person_id, caller.position, caller.ai)
    assert store.caller(kim.laptop_id).position == "none"


def test_the_owner_is_changed_only_on_the_jetson(store):
    vlad, rivera, sam = make_team(store)
    for call, args in ((store.rename, (vlad.person_id, "V", rivera)),
                       (store.remove_person, (vlad.person_id, rivera)),
                       (store.set_position, (vlad.person_id, "builder", rivera)),
                       (store.set_ai, (vlad.person_id, False, rivera)),
                       (store.remove_laptop_by_id, (vlad.laptop_id, rivera)),
                       (store.new_laptop_code, (vlad.person_id, rivera, NOW)),
                       (store.cancel_code, (vlad.person_id, rivera)),
                       (store.rename, (vlad.person_id, "V", vlad)),
                       (store.set_ai, (vlad.person_id, False, vlad)),
                       (store.remove_laptop_by_id, (vlad.laptop_id, vlad))):
        assert str(refused("owner", call, *args)) == OWNER, call
    assert store.caller(vlad.laptop_id) == vlad
    store.rename(vlad.person_id, "Vlad Z", JETSON)
    store.set_ai(vlad.person_id, False, JETSON)
    assert (store.caller(vlad.laptop_id).name, store.caller(vlad.laptop_id).ai) == ("Vlad Z", False)


def test_the_app_can_switch_the_ai_off_and_never_on(store):
    vlad, rivera, sam = make_team(store)
    store.set_ai(sam.person_id, True, JETSON)
    assert store.caller(sam.laptop_id).ai is True
    store.set_ai(sam.person_id, False, rivera)
    assert store.caller(sam.laptop_id).ai is False
    for target in (sam, rivera):
        error = refused("rights", store.set_ai, target.person_id, True, rivera)
        assert str(error) == "Only Vlad can switch the AI on, on the Jetson."
    assert store.caller(sam.laptop_id).ai is False and store.caller(rivera.laptop_id).ai is False


def test_the_last_mentor_cannot_remove_themselves_or_change_their_own_position_in_the_app(store):
    vlad, rivera, sam = make_team(store)
    store.set_position(vlad.person_id, "builder", JETSON)
    for call, args in ((store.set_position, (rivera.person_id, "lead", rivera)),
                       (store.remove_person, (rivera.person_id, rivera))):
        assert str(refused("mentor", call, *args)) == "The team needs at least one mentor."
    assert mentors(store) == ["Ms. Rivera"]
    store.set_position(sam.person_id, "mentor", rivera)
    store.set_position(rivera.person_id, "lead", rivera)
    assert mentors(store) == ["Sam Lee"]


def test_two_mentors_demoting_each_other_at_once_leave_one_mentor(db_path):
    store = Store(db_path)
    vlad, rivera, sam = make_team(store)
    store.set_position(vlad.person_id, "builder", JETSON)
    store.set_position(sam.person_id, "mentor", JETSON)
    sam = store.caller(sam.laptop_id)
    start = threading.Barrier(2)
    results = {}

    def demote(me, other):
        own = Store(db_path)
        start.wait()
        try:
            own.set_position(other.person_id, "builder", me)
            results[me.name] = "done"
        except TeamRefused as error:
            results[me.name] = error.problem

    threads = [threading.Thread(target=demote, args=pair) for pair in ((rivera, sam), (sam, rivera))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results.values()) == ["done", "rights"]
    assert len(mentors(store)) == 1


def test_the_jetson_can_leave_the_team_without_a_mentor(store):
    vlad, rivera, sam = make_team(store)
    store.set_position(vlad.person_id, "builder", JETSON)
    store.set_position(rivera.person_id, "lead", JETSON)
    assert mentors(store) == []
    store.set_position(rivera.person_id, "mentor", JETSON)
    store.remove_person(rivera.person_id, JETSON)
    assert mentors(store) == []


# removing


def test_removing_a_person_switches_off_all_their_laptops_and_kills_their_codes(store, db_path):
    vlad, rivera, sam = make_team(store)
    key, kim = member(store, "Kim", "builder")
    key2, _ = another_laptop(store, kim)
    waiting = store.new_laptop_code(kim.person_id, kim, NOW)
    store.remove_person(kim.person_id, rivera)
    for k in (key, key2):
        assert store.caller_for_key(k) is None and store.laptop_for_key(k) is None and store.key_was_removed(k)
    assert store.caller(kim.laptop_id) is None
    refused("cancelled", store.check_code, waiting.code, HERE, NOW)
    assert person(store, kim.person_id) is None
    refused("not_found", store.set_position, kim.person_id, "lead", rivera)
    assert store.caller(sam.laptop_id) == sam
    with sqlite3.connect(db_path) as db:
        assert db.execute("SELECT count(*) FROM laptops WHERE person_id=? AND removed_at IS NULL",
                          (kim.person_id,)).fetchone()[0] == 0
        assert db.execute("SELECT removed_at FROM people WHERE id=?", (kim.person_id,)).fetchone()[0] is not None


def test_removing_one_laptop_stops_only_its_key_and_its_codes(store):
    vlad, rivera, sam = make_team(store)
    first_key, first = member(store, "Kim", "builder")
    second_key, second = another_laptop(store, first)
    own_code = store.new_laptop_code(first.person_id, first, NOW)   # made on the first laptop
    invite = store.invite("Ana Cruz", "builder", rivera, NOW)
    store.remove_laptop_by_id(first.laptop_id, second)   # Kim removes their own other laptop
    assert store.caller_for_key(first_key) is None and store.key_was_removed(first_key)
    assert store.caller_for_key(second_key) == second
    refused("cancelled", store.check_code, own_code.code, HERE, NOW)
    assert store.check_code(invite.code, HERE, NOW) == ("Ana Cruz", "builder")
    assert [laptop["id"] for laptop in person(store, first.person_id)["laptops"]] == [second.laptop_id]
    refused("not_found", store.remove_laptop_by_id, first.laptop_id, rivera)
    assert store.remove_laptop(second.laptop_name) is True and store.remove_laptop(second.laptop_name) is False
    assert store.caller_for_key(second_key) is None


def test_at_most_10_waiting_invites_and_one_laptop_code_per_person(store):
    vlad, rivera, sam = make_team(store)
    store.invite("Old", "builder", JETSON, NOW - timedelta(hours=25))   # one that ran out is not waiting
    waiting = [store.invite(f"Person {i}", "builder", JETSON if i % 2 else rivera, NOW) for i in range(10)]
    for by in (JETSON, rivera):
        error = refused("invites", store.invite, "Zoe", "builder", by, NOW)
        assert str(error) == "There are 10 invites waiting, the most. Cancel one first."
    assert store.new_laptop_code(sam.person_id, sam, NOW)   # a laptop code is not an invite
    again = store.new_laptop_code(waiting[0].person_id, rivera, NOW)   # replaces Person 0's invite
    refused("cancelled", store.check_code, waiting[0].code, HERE, NOW)
    assert store.check_code(again.code, HERE, NOW) == ("Person 0", "builder")
    first = store.new_laptop_code(sam.person_id, sam, NOW)
    second = store.new_laptop_code(sam.person_id, rivera, NOW)
    refused("cancelled", store.check_code, first.code, HERE, NOW)
    assert store.check_code(second.code, HERE, NOW) == ("Sam Lee", "builder")
    store.cancel_code(waiting[1].person_id, rivera, NOW)
    assert store.invite("Zoe", "builder", rivera, NOW).name == "Zoe"
    refused("invites", store.invite, "Ana", "builder", JETSON, NOW)
    team = {p["name"]: p for p in store.team(NOW)}
    assert team["Person 0"]["code"]["for_new_person"] == 1 and team["Sam Lee"]["code"]["for_new_person"] == 0
    assert team["Person 2"]["code"]["made_by_laptop"] == rivera.laptop_id
    assert team["Person 1"]["code"] is None and team["Old"]["ran_out"] is True and team["Person 1"]["ran_out"] is False


def test_an_invite_needs_a_position_that_gives_a_job(store):
    vlad, rivera, sam = make_team(store)
    for by in (JETSON, rivera):
        error = refused("position", store.invite, "Zoe", "none", by, NOW)
        assert str(error) == "Invite someone as a Builder, a Mechanical lead or a Mentor."
        refused("position", store.invite, "Zoe", "boss", by, NOW)
    error = refused("position", store.set_position, sam.person_id, "boss", rivera)
    assert str(error) == "There is no position called boss."
    assert store.person_named("Zoe") is None


# the owner


def test_the_first_mentor_invited_on_the_jetson_is_the_owner_with_the_ai_off(db_path, tmp_path):
    store = Store(db_path)
    sam = store.invite("Sam Lee", "builder", JETSON, NOW)
    rivera = store.invite("Ms. Rivera", "mentor", JETSON, NOW)
    ana = store.invite("Ana Cruz", "mentor", JETSON, NOW)
    team = store.team(NOW)
    assert [(p["name"], p["is_owner"], p["ai"]) for p in team] == [
        ("Ms. Rivera", True, False), ("Sam Lee", False, False), ("Ana Cruz", False, False)]
    _, caller = join(store, rivera.code)
    assert (caller.is_owner, caller.ai, caller.position) == (True, False, "mentor")
    store.set_owner(ana.person_id)
    assert [p["name"] for p in store.team(NOW) if p["is_owner"]] == ["Ana Cruz"]
    assert person(store, sam.person_id)["is_owner"] is False

    fresh = Store(tmp_path / "fresh" / "ftccad.db")   # add-laptop on a new Jetson: its owner starts with the AI off
    laptop = fresh.laptop_for_key(fresh.add_laptop("desk"))
    owner = fresh.caller(laptop)
    assert (owner.name, owner.position, owner.is_owner, owner.ai) == ("Vlad", "mentor", True, False)


def test_a_mentor_in_the_app_never_makes_an_owner(store):
    vlad, rivera, sam = make_team(store)
    store.remove_person(vlad.person_id, JETSON)
    new = store.invite("Zoe", "mentor", rivera, NOW)
    assert [p["name"] for p in store.team(NOW) if p["is_owner"]] == []
    assert person(store, new.person_id)["is_owner"] is False


# the change list


def test_every_change_is_in_the_change_list_with_live_names(store):
    vlad, rivera, sam = make_team(store)
    store.set_position(sam.person_id, "lead", rivera)
    store.set_ai(sam.person_id, True, JETSON)
    store.set_ai(sam.person_id, False, rivera)
    store.rename(sam.person_id, "Sam L.", rivera)
    store.new_laptop_code(sam.person_id, rivera, NOW)
    store.cancel_code(sam.person_id, rivera, NOW)
    _, sam2 = another_laptop(store, sam, by=sam, laptop="Sam's desktop")
    store.remove_laptop_by_id(sam2.laptop_id, rivera)
    store.set_position(sam.person_id, "none", rivera)
    store.set_owner(rivera.person_id)
    store.remove_person(sam.person_id, rivera)
    texts = [change["text"] for change in store.changes()]
    assert texts == [
        "Ms. Rivera removed Sam L. (removed) from the team",
        "Vlad (on the Jetson) made Ms. Rivera the owner",
        "Ms. Rivera took away Sam L. (removed)'s position",
        "Ms. Rivera removed the laptop Sam's desktop of Sam L. (removed)",
        "Sam L. (removed) joined on Sam's desktop",
        "Sam L. (removed) made a code for another laptop of Sam L. (removed)",
        "Ms. Rivera cancelled the code for Sam L. (removed)",
        "Ms. Rivera made a code for another laptop of Sam L. (removed)",
        "Ms. Rivera renamed Sam Lee to Sam L. (removed)",
        "Ms. Rivera switched the AI off for Sam L. (removed)",
        "Vlad (on the Jetson) switched the AI on for Sam L. (removed)",
        "Ms. Rivera made Sam L. (removed) a Mechanical lead",
        "Sam L. (removed) joined on Sam Lee's laptop",   # the laptop's name as it was given
        "Vlad (on the Jetson) invited Sam L. (removed) as a Builder",
        "Ms. Rivera joined on Ms. Rivera's laptop",
        "Vlad (on the Jetson) invited Ms. Rivera as a Mentor",
        "Vlad joined on Vlad's laptop",
        "The Jetson made Vlad the owner",
        "The Jetson invited Vlad as a Mentor",
    ]
    assert all(change["at"] for change in store.changes())


def test_each_change_says_who_and_where(store, db_path):
    vlad, rivera, sam = make_team(store)
    store.set_position(sam.person_id, "lead", rivera)
    store.rename(sam.person_id, "Sam L.", JETSON)
    store.set_ai(sam.person_id, True, JETSON)
    with sqlite3.connect(db_path) as db:
        rows = db.execute("SELECT by_person, on_jetson, kind, person_id, detail FROM team_changes "
                          "WHERE person_id=? ORDER BY n", (sam.person_id,)).fetchall()
    assert rows == [
        (None, 1, "invite", sam.person_id, '{"position": "builder"}'),
        (sam.person_id, 0, "join", sam.person_id, '{"laptop": "Sam Lee\'s laptop"}'),
        (rivera.person_id, 0, "position", sam.person_id, '{"position": "lead"}'),
        (None, 1, "rename", sam.person_id, '{"from": "Sam Lee"}'),
        (None, 1, "ai", sam.person_id, '{"on": true}'),
    ]


def test_a_typed_name_gives_no_rights(store):
    vlad, rivera, sam = make_team(store)
    _, kim = member(store, "Kim", "builder", laptop="Ms. Rivera")
    _, lee = member(store, "Vlad (on the Jetson)", "builder", laptop="Vlad")
    for caller in (kim, lee):
        assert (caller.position, caller.is_owner, caller.ai) == ("builder", False, False)
        assert str(refused("rights", store.invite, "Zoe", "mentor", caller, NOW)) == NOT_MENTOR
    assert kim.laptop_name == "Ms. Rivera" and store.person_named("Ms. Rivera")["id"] == rivera.person_id


def test_seen_is_kept_per_laptop_and_shown_per_person(store):
    vlad, rivera, sam = make_team(store)
    store.seen(sam.laptop_id, NOW + timedelta(hours=1))
    entry = person(store, sam.person_id)
    assert entry["laptops"] == [{"id": sam.laptop_id, "name": "Sam Lee's laptop",
                                 "seen_at": "2026-12-19T11:00:00+00:00"}]
    assert entry["seen_at"] == "2026-12-19T11:00:00+00:00"
    assert store.team(NOW)[0]["name"] == "Vlad"


def test_nobody_renames_themselves_in_the_app(store):
    vlad, rivera, sam = make_team(store)
    assert str(refused("rights", store.rename, rivera.person_id, "Ms. R", rivera)) == \
        "Ask a mentor or the Jetson to change your name."
    assert str(refused("rights", store.rename, sam.person_id, "Sam L.", sam)) == NOT_MENTOR
    store.set_position(sam.person_id, "mentor", JETSON)
    store.rename(rivera.person_id, "Ms. R", store.caller(sam.laptop_id))   # a mentor renames someone else
    store.rename(rivera.person_id, "Ms. Rivera", JETSON)
    assert store.caller(rivera.laptop_id).name == "Ms. Rivera"


def test_seen_is_written_at_most_once_a_minute(store):
    vlad, rivera, sam = make_team(store)   # joined at NOW: seen then

    def seen_at():
        return person(store, sam.person_id)["laptops"][0]["seen_at"]

    store.seen(sam.laptop_id, NOW + timedelta(seconds=59))
    assert seen_at() == "2026-12-19T10:00:00+00:00"
    store.seen(sam.laptop_id, NOW + timedelta(seconds=60))
    assert seen_at() == "2026-12-19T10:01:00+00:00"
    store.seen(sam.laptop_id, NOW + timedelta(seconds=90))
    assert seen_at() == "2026-12-19T10:01:00+00:00"
    store.seen(sam.laptop_id, NOW)   # the clock went back: written again
    assert seen_at() == "2026-12-19T10:00:00+00:00"


def test_a_code_from_someone_else_dies_when_the_ai_is_switched_on(store):
    vlad, rivera, sam = make_team(store)
    code = store.new_laptop_code(sam.person_id, rivera, NOW).code   # fine while Sam's AI is off
    store.set_ai(sam.person_id, True, JETSON)
    refused("cancelled", store.check_code, code, HERE, NOW)
    refused("cancelled", store.join, code, "", new_key()[1], None, HERE, NOW)
    own = store.new_laptop_code(sam.person_id, sam, NOW).code   # Sam's own code still works
    _, caller = join(store, own)
    assert (caller.person_id, caller.ai) == (sam.person_id, True)


def test_a_code_from_someone_else_dies_when_the_person_becomes_the_owner(store):
    vlad, rivera, sam = make_team(store)
    code = store.new_laptop_code(sam.person_id, rivera, NOW).code
    store.set_owner(sam.person_id)
    refused("cancelled", store.join, code, "", new_key()[1], None, HERE, NOW)
    _, caller = join(store, store.new_laptop_code(sam.person_id, JETSON, NOW).code)
    assert caller.is_owner is True


def test_a_join_checks_the_ai_and_the_owner_mark_again(store, db_path):
    """Even if the code was not cancelled when the AI went on (belt and braces)."""
    vlad, rivera, sam = make_team(store)
    code = store.new_laptop_code(sam.person_id, rivera, NOW).code
    with sqlite3.connect(db_path) as db:
        db.execute("UPDATE people SET ai=1 WHERE id=?", (sam.person_id,))
    refused("cancelled", store.join, code, "", new_key()[1], None, HERE, NOW)


def test_a_first_invite_from_a_mentor_dies_when_the_ai_is_switched_on_but_the_jetsons_does_not(store):
    vlad, rivera, sam = make_team(store)
    zoe = store.invite("Zoe", "builder", rivera, NOW)
    store.set_ai(zoe.person_id, True, JETSON)
    refused("cancelled", store.join, zoe.code, "", new_key()[1], None, HERE, NOW)
    ana = store.invite("Ana Cruz", "builder", JETSON, NOW)
    store.set_ai(ana.person_id, True, JETSON)
    _, caller = join(store, ana.code)
    assert (caller.name, caller.ai) == ("Ana Cruz", True)


def test_cancelling_leaves_a_code_that_ran_out_as_it_was(store, db_path):
    vlad, rivera, sam = make_team(store)
    old = store.invite("Old", "builder", rivera, NOW - timedelta(hours=25))
    store.cancel_code(old.person_id, rivera, NOW)
    error = refused("ran_out", store.check_code, old.code, HERE, NOW)
    assert error.at == old.expires_at
    with sqlite3.connect(db_path) as db:
        assert db.execute("SELECT cancelled_at FROM codes WHERE person_id=?", (old.person_id,)).fetchone() == (None,)
        assert db.execute("SELECT count(*) FROM team_changes WHERE kind='cancel'").fetchone()[0] == 0
    assert next(p for p in store.team(NOW) if p["id"] == old.person_id)["ran_out"] is True


def test_two_laptops_joining_with_the_same_code_at_once_make_one_laptop(db_path):
    store = Store(db_path)
    code = store.invite("Sam Lee", "builder", JETSON, NOW).code
    start = threading.Barrier(2)
    results = []

    def take():
        own = Store(db_path)
        start.wait()
        try:
            results.append(own.join(code, "", new_key()[1], None, HERE, NOW).name)
        except TeamRefused as error:
            results.append(error.problem)

    threads = [threading.Thread(target=take) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results) == ["Sam Lee", "used"]
    assert len(store.team(NOW)[0]["laptops"]) == 1
