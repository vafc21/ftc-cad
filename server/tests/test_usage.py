"""How much of the plans is used. The programs are fake_cli.py, with the answers recorded from the real ones."""
import asyncio
import json
import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest

import ftccad_server.usage as usage_module
from fake_cli import USAGE_ANSWERS, fake_adapters
from ftccad_server.adapters import ClaudeAdapter, CodexAdapter
from ftccad_server.models import load_models
from ftccad_server.share import FRESH_S, Share
from ftccad_server.usage import Limit, Usage, read_claude, read_codex
from test_jobs import Launches, running

NOW = datetime(2026, 12, 17, 20, 10, tzinfo=UTC)   # 3:10pm in New York
CLAUDE = json.loads((USAGE_ANSWERS / "claude-usage.json").read_text())
CODEX = [json.loads(line) for line in (USAGE_ANSWERS / "codex-usage.jsonl").read_text().splitlines()]
IDS = {model.id for model in load_models()}
WEEK = "Current week (all models): 30% used"
NOTHING = {"checked_at": None, "age_s": None, "limits": []}
CLAUDE_LIMITS = [
    {"window": "week", "model": None, "used_percent": 30, "resets_at": "2026-12-18T04:00:00+00:00"},
    {"window": "week", "model": "fable", "used_percent": 16, "resets_at": "2026-12-18T04:00:00+00:00"}]
CODEX_LIMITS = [{"window": "week", "model": None, "used_percent": 56, "resets_at": "2026-12-21T22:28:47+00:00"}]


# ---- reading Claude's text ----

def claude(*lines, now=NOW):
    return read_claude("\n".join(lines), IDS, now)


def test_the_recorded_text_of_claude():
    assert read_claude(CLAUDE["result"], IDS, NOW) == [Limit(**limit) for limit in CLAUDE_LIMITS]


def test_line_ends_and_blanks_at_the_end_do_not_matter():
    assert claude(f"{WEEK} \r", "Current week (Fable): 1% used\t") == [
        Limit("week", None, 30, None), Limit("week", "fable", 1, None)]


def test_the_expected_form_of_a_session():
    assert claude("Current session: 12% used · resets 4pm (America/New_York)") == [
        Limit("session", None, 12, "2026-12-17T21:00:00+00:00")]


@pytest.mark.parametrize("now, resets, expected", [
    ("2026-12-17T20:10", "8:10pm", "2026-12-18T01:10:00+00:00"),   # 5 hours, the length of a session
    ("2026-12-17T20:10", "8:11pm", None),
    ("2026-12-17T20:10", "3pm", None),                             # ten minutes ago; not tomorrow
    ("2026-12-18T04:30", "1am", "2026-12-18T06:00:00+00:00"),
    ("2027-11-07T05:40", "1:30am", None),                          # the clocks go back: 1:40am, for the first time
    ("2027-11-07T06:40", "1:30am", None),                          # and for the second time
])
def test_a_session_resets_within_5_hours(now, resets, expected):
    now = datetime.fromisoformat(now).replace(tzinfo=UTC)
    assert claude(f"Current session: 12% used · resets {resets} (America/New_York)", now=now) == [
        Limit("session", None, 12, expected)]


@pytest.mark.parametrize("heading, window", [
    ("session", "session"), ("day", "day"), ("week", "week"), ("month (all models)", "month"),
    ("fortnight", "other"), ("5-hour block (all models)", "other"),
])
def test_windows_of_claude(heading, window):
    assert claude(f"Current {heading}: 1% used") == [Limit(window, None, 1, None)]


@pytest.mark.parametrize("resets, expected", [
    ("3pm (America/New_York)", "2026-12-18T20:00:00+00:00"),          # ten minutes ago, so tomorrow
    ("3:45pm (America/New_York)", "2026-12-17T20:45:00+00:00"),
    ("12am (America/New_York)", "2026-12-18T05:00:00+00:00"),
    ("12pm (America/New_York)", "2026-12-18T17:00:00+00:00"),
    ("9am (Asia/Tokyo)", "2026-12-18T00:00:00+00:00"),                # there it is the 18th already
    ("Dec 18 at 1:30am (America/New_York)", "2026-12-18T06:30:00+00:00"),
    ("Jan 2 at 5am (America/New_York)", "2027-01-02T10:00:00+00:00"),  # next year
    ("Dec 17 at 3pm (America/New_York)", None),                       # just over; not in a year
    ("3pm", None), ("3pm (Mars/Base)", None), ("3pm (../../etc/passwd)", None), ("3pm ()", None),
    ("13pm (America/New_York)", None), ("15:00 (America/New_York)", None), ("soon (America/New_York)", None),
    ("Feb 30 at 3pm (America/New_York)", None), ("at 3pm (America/New_York)", None), ("", None),
])
def test_reset_times_of_claude(resets, expected):
    assert claude(f"{WEEK} · day 7 of 7 · resets {resets}") == [Limit("week", None, 30, expected)]


def test_a_reset_after_the_clocks_change():
    now = datetime(2027, 3, 14, 5, tzinfo=UTC)   # midnight in New York; at 2am the clocks go forward
    assert claude(f"{WEEK} · resets 3pm (America/New_York)", now=now)[0].resets_at == "2027-03-14T19:00:00+00:00"


@pytest.mark.parametrize("used, expected", [
    ("0%", 0), ("100%", 100), ("12.5%", 12.5),
    ("101%", None), ("-5%", None), ("<1%", None), ("some%", None), ("", None), ("30", None), ("9" * 400 + "%", None),
    ("1.2.3%", None),
])
def test_percentages_of_claude(used, expected):
    good = "Current session: 7% used"
    rest = [Limit("session", None, 7, None)]
    assert claude(f"Current week: {used} used", good) == (
        rest if expected is None else [Limit("week", None, expected, None), *rest])


def test_names_of_models_in_any_case():
    assert claude("Current week (All Models): 3% used", "Current week (OPUS): 5% used") == [
        Limit("week", None, 3, None), Limit("week", "opus", 5, None)]


def test_a_limit_for_a_model_we_do_not_have_is_left_out():
    assert claude("Current week (Mystery): 80% used", "Current week (Opus): 5% used") == [Limit("week", "opus", 5, None)]


@pytest.mark.parametrize("ids, found", [
    (["Opus"], "Opus"), (["claude-opus-5-5"], "claude-opus-5-5"), (["opus[1m]"], "opus[1m]"),
    (["claude-Opus-5-5", "fable"], "claude-Opus-5-5"), (["claude-opus-5-5", "opus"], "opus"),
    (["octopus"], None), (["opus2"], None),
    (["claude-opus-5-5", "opus[1m]"], None),   # it could be either
])
def test_the_name_of_a_model_is_found_in_its_id(ids, found):
    assert [limit.model for limit in read_claude("Current week (Opus): 5% used", ids, NOW)] == ([found] if found else [])


def test_nothing_after_the_private_heading_is_read():
    for heading in ("What's contributing to your usage?", "What’s contributing to your limits?"):
        assert claude(WEEK, "", heading, "Current week (Opus): 99% used") == [Limit("week", None, 30, None)]


@pytest.mark.parametrize("text", [
    "", "Nothing here", "Current plan", "Usage: 30%", "current week: 30% used", " · ".join(["Current week: "] * 3),
    "You are on Current week: 30% used",
])
def test_text_we_cannot_read_gives_nothing(text):
    assert claude(text) == []


# ---- reading Codex's answer ----

def codex(**limits):
    return read_codex({"rateLimits": limits}, NOW)


def test_the_recorded_answer_of_codex():
    assert read_codex(CODEX[-1]["result"], NOW) == [Limit(**limit) for limit in CODEX_LIMITS]


def test_both_windows_of_codex():
    assert codex(primary={"usedPercent": 12.5, "windowDurationMins": 300, "resetsAt": 1797892127},
                 secondary={"usedPercent": 0, "windowDurationMins": 10080, "resetsAt": None}) == [
        Limit("session", None, 12.5, "2026-12-21T22:28:47+00:00"), Limit("week", None, 0, None)]


@pytest.mark.parametrize("minutes, window", [
    (300, "session"), (1440, "day"), (10080, "week"), (43200, "month"), (60, "other"), (None, "other"),
    ("300", "other"), ([300], "other"),
])
def test_windows_of_codex(minutes, window):
    assert codex(primary={"usedPercent": 1, "windowDurationMins": minutes}) == [Limit(window, None, 1, None)]


@pytest.mark.parametrize("used", [None, "56", True, -1, 100.5, float("nan"), float("inf"), [56], 10**400])
def test_percentages_codex_cannot_mean(used):
    assert codex(primary={"usedPercent": used, "windowDurationMins": 300},
                 secondary={"usedPercent": 3, "windowDurationMins": 10080}) == [Limit("week", None, 3, None)]


@pytest.mark.parametrize("resets", [
    "soon", True, float("nan"), 1e300, 10**400, {}, 1797892127000, 0, -5, int(NOW.timestamp())])   # or not in the future
def test_reset_times_codex_cannot_mean(resets):
    assert codex(primary={"usedPercent": 1, "windowDurationMins": 300, "resetsAt": resets})[0].resets_at is None


@pytest.mark.parametrize("answer", [
    {}, {"rateLimits": None}, {"rateLimits": []}, {"rateLimits": {"primary": None, "secondary": None}},
    {"rateLimits": {"primary": 5}},
])
def test_an_answer_of_codex_without_limits_gives_nothing(answer):
    assert read_codex(answer, NOW) == []


# ---- asking ----

class Spy(Launches):
    """Also notes what the programs get on stdin."""

    async def __call__(self, job_id, cli, argv, env):
        process = await super().__call__(job_id, cli, argv, env)
        process.cli, process.sent, write = cli, b"", process.stdin.write

        def noting(data):
            process.sent += data
            write(data)

        process.stdin.write = noting
        return process


class Rig:
    def __init__(self):
        self.adapters = fake_adapters("plate", 1)
        self.launches = Spy()
        self.answers = []   # what was handed on: (cli, limits, at)
        self.usage = Usage(self.adapters, load_models(), self.launches,
                           on_answer=lambda *answer: self.answers.append(answer))

    def mode(self, mode, *clis):
        for cli in clis or self.adapters:
            self.adapters[cli].usage_mode = mode

    def says(self, cli, path, content):
        """What the program answers from now on."""
        self.adapters[cli].usage_answer = path
        if content is not None:
            path.with_suffix(".new").write_text(content)
            path.with_suffix(".new").rename(path)   # whole, as soon as it is there

    def rows(self):
        return {row["cli"]: {name: row[name] for name in NOTHING} for row in self.usage.answer()}

    async def settled(self):
        """The answer when no check runs any more."""
        while tasks := [p.task for p in self.usage._programs.values() if p.task is not None]:
            await asyncio.wait(tasks)
        return self.rows()

    def asked(self):
        return [process.cli for process in self.launches]


@pytest.fixture
async def rig(monkeypatch):
    monkeypatch.setattr(usage_module, "_now", lambda: NOW)
    rig = Rig()
    yield rig
    await rig.usage.close()
    assert not any(running(process) for process in rig.launches)


async def test_the_first_request_gets_nothing_known_and_starts_the_checks(rig):
    await asyncio.sleep(0.05)
    assert rig.launches == []   # nobody asked
    assert rig.usage.answer() == [{"cli": "claude", "label": "Claude", **NOTHING}, {"cli": "codex", "label": "GPT", **NOTHING}]
    rows = await rig.settled()
    assert rows["claude"] == {"checked_at": "2026-12-17T20:10:00+00:00", "age_s": 0, "limits": CLAUDE_LIMITS}
    assert rows["codex"] == {"checked_at": "2026-12-17T20:10:00+00:00", "age_s": 0, "limits": CODEX_LIMITS}
    assert sorted(rig.asked()) == ["claude", "codex"]


async def test_the_programs_are_started_like_those_of_jobs(rig, monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "CODEX_API_KEY", "ANTHROPIC_BASE_URL"):
        monkeypatch.setenv(name, "never")
    rig.usage.answer()
    await rig.settled()
    real = {"claude": ClaudeAdapter().usage_command(), "codex": CodexAdapter().usage_command()}
    assert len({process.job_id for process in rig.launches}) == 2
    for process in rig.launches:
        assert process.argv[-len(real[process.cli]):] == real[process.cli]
        assert set(process.env) <= {"PATH", "HOME", "USER", "LANG", "LC_ALL", "TMPDIR"}
        assert str(uuid.UUID(process.job_id)) == process.job_id   # on the Jetson it names a file
        assert not running(process)


async def test_codex_gets_three_messages_and_no_other(rig):
    rig.usage.answer()
    await rig.settled()
    sent = {process.cli: process.sent for process in rig.launches}
    assert sent["claude"] == b""
    hello, *rest = [json.loads(line) for line in sent["codex"].splitlines()]
    assert (hello["id"], hello["method"]) == (1, "initialize")
    assert rest == [{"method": "initialized"},
                    {"id": 2, "method": "account/rateLimits/read", "params": {"excludeResetCreditDetails": True}}]


async def test_an_answer_is_asked_for_again_only_when_it_is_old(rig, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(usage_module, "monotonic", lambda: clock[0])
    rig.usage.answer()
    await rig.settled()
    clock[0] += 299
    assert (await rig.settled())["claude"]["age_s"] == 299
    assert len(rig.launches) == 2
    clock[0] += 1.5
    assert rig.rows()["claude"]["age_s"] == 300   # the old answer, at once
    assert (await rig.settled())["claude"]["age_s"] == 0
    assert sorted(rig.asked()) == ["claude", "claude", "codex", "codex"]


async def test_the_age_does_not_follow_the_clock_on_the_wall(rig, monkeypatch):
    rig.usage.answer()
    await rig.settled()
    for jump in (timedelta(days=-400), timedelta(days=400)):
        monkeypatch.setattr(usage_module, "_now", lambda: NOW + jump)
        row = rig.rows()["claude"]
        assert row["age_s"] in (0, 1, 2) and type(row["age_s"]) is int
        assert row["checked_at"] == "2026-12-17T20:10:00+00:00"
    await rig.settled()
    assert len(rig.launches) == 2


async def test_many_requests_at_once_start_one_check_for_each_program(rig, tmp_path, monkeypatch):
    monkeypatch.setattr(usage_module, "MAX_AGE_S", 0)
    rig.says("claude", tmp_path / "claude", None)
    rig.says("codex", tmp_path / "codex", None)
    for _ in range(20):
        assert rig.rows() == {"claude": NOTHING, "codex": NOTHING}
        await asyncio.sleep(0.01)
    assert sorted(rig.asked()) == ["claude", "codex"]
    monkeypatch.setattr(usage_module, "MAX_AGE_S", 300)
    rig.says("claude", tmp_path / "claude", json.dumps(CLAUDE))
    rig.says("codex", tmp_path / "codex", "\n".join(map(json.dumps, CODEX)))
    rows = await rig.settled()
    assert rows["claude"]["limits"] == CLAUDE_LIMITS and rows["codex"]["limits"] == CODEX_LIMITS


async def test_a_finished_job_starts_a_check_of_its_program_whatever_the_age(rig):
    rig.usage.answer()
    await rig.settled()
    rig.usage.job_ended("codex")
    assert (await rig.settled())["codex"]["limits"] == CODEX_LIMITS
    assert rig.asked()[2:] == ["codex"]


async def test_jobs_that_finish_during_a_check_start_one_more_after_it(rig, tmp_path):
    """The check that runs may have missed what they used."""
    rig.says("claude", tmp_path / "claude", None)
    for _ in range(3):
        rig.usage.job_ended("claude")
        await asyncio.sleep(0.02)
    assert rig.asked() == ["claude"]
    rig.says("claude", tmp_path / "claude", json.dumps(CLAUDE))
    while len(rig.launches) < 2:
        await asyncio.sleep(0.01)
    assert not running(rig.launches[0])
    await rig.settled()
    assert rig.asked().count("claude") == 2


@pytest.mark.parametrize("mode", ["usage_noisy", "usage_leaves_helper"])
async def test_an_answer_with_trouble_around_it_counts(rig, mode):
    rig.mode(mode)
    rig.usage.answer()
    rows = await rig.settled()
    assert rows["claude"]["limits"] == CLAUDE_LIMITS and rows["codex"]["limits"] == CODEX_LIMITS


@pytest.mark.parametrize("mode", ["usage_crash", "usage_silent", "usage_hang", "usage_flood"])
async def test_a_failed_check_changes_nothing_and_is_not_repeated_at_once(rig, monkeypatch, caplog, mode):
    caplog.set_level("DEBUG")
    monkeypatch.setattr(usage_module, "ASK_S", 1)
    monkeypatch.setattr("ftccad_server.launch.POLITE_S", 0.1)
    clock = [1000.0]
    monkeypatch.setattr(usage_module, "monotonic", lambda: clock[0])
    rig.mode(mode)
    rig.usage.answer()
    assert await rig.settled() == {"claude": NOTHING, "codex": NOTHING}   # never known
    rig.mode("usage_ok")
    clock[0] += 299
    rig.rows()
    assert await rig.settled() == {"claude": NOTHING, "codex": NOTHING}
    assert len(rig.launches) == 2
    clock[0] += 1
    rig.rows()
    known = await rig.settled()
    assert known["claude"]["limits"] == CLAUDE_LIMITS and known["codex"]["limits"] == CODEX_LIMITS
    rig.mode(mode)
    clock[0] += 400
    rig.rows()
    monkeypatch.setattr(usage_module, "_now", lambda: NOW + timedelta(seconds=400))
    later = await rig.settled()   # known before, so that stays, with its age
    assert later == {cli: {**row, "age_s": 400} for cli, row in known.items()}
    assert len(rig.launches) == 6
    assert caplog.text.count("is not known") == 4   # one line for each failure, and nothing of what they printed
    assert "secret" not in caplog.text and "4711" not in caplog.text


async def test_a_program_that_hangs_is_stopped_after_20_seconds_with_its_children(rig, monkeypatch):
    assert usage_module.ASK_S == 20
    monkeypatch.setattr(usage_module, "ASK_S", 0.5)
    rig.mode("usage_hang")
    began = time.monotonic()
    rig.usage.answer()
    await rig.settled()
    assert 0.5 <= time.monotonic() - began < 5
    assert len(rig.launches) == 2 and not any(running(process) for process in rig.launches)


async def test_claude_is_not_listened_to_for_long_if_it_prints_without_end(rig, caplog):
    rig.mode("usage_flood")
    rig.usage.job_ended("claude")
    while rig.usage._programs["claude"].task is not None:   # long before the 20 seconds are over
        await asyncio.sleep(0.01)
    assert "the answer is too long" in caplog.text


async def test_the_end_of_the_answer_may_come_after_the_end_of_the_program():
    class Ended:
        def __init__(self):
            self.stdin, self.stdout = self, asyncio.StreamReader()

        def close(self):
            pass

        async def wait(self):
            return 0

    process = Ended()
    text = json.dumps(CLAUDE).encode()
    process.stdout.feed_data(text[:50])
    asyncio.get_running_loop().call_later(0.1, process.stdout.feed_data, text[50:])
    asyncio.get_running_loop().call_later(0.1, process.stdout.feed_eof)
    assert len(await usage_module._ask_claude(process, usage_module._Program(ClaudeAdapter(), frozenset(IDS)))) == 2


async def test_a_program_that_is_not_installed_is_not_known(rig, monkeypatch):
    for adapter in rig.adapters.values():
        monkeypatch.setattr(adapter, "usage_command", lambda: ["no-such-program-here"])
    rig.usage.answer()
    assert await rig.settled() == {"claude": NOTHING, "codex": NOTHING}


@pytest.mark.parametrize("answer", [
    {**CLAUDE, "num_turns": 1}, {**CLAUDE, "num_turns": 1, "is_error": True, "result": "secret"},
    {**CLAUDE, "num_turns": "0"},
])
async def test_claude_is_never_asked_again_if_asking_used_the_plan(rig, monkeypatch, caplog, tmp_path, answer):
    monkeypatch.setattr(usage_module, "MAX_AGE_S", 0)
    rig.says("claude", tmp_path / "claude", None)
    rig.usage.job_ended("claude")
    while not rig.launches:
        await asyncio.sleep(0.01)
    rig.usage.job_ended("claude")   # also not right after it
    rig.says("claude", tmp_path / "claude", json.dumps(answer))
    while rig.usage._programs["claude"].task is not None:
        await asyncio.sleep(0.01)
    for _ in range(3):
        assert rig.rows()["claude"] == NOTHING
        rig.usage.job_ended("claude")
        await asyncio.sleep(0.02)
    assert rig.asked().count("claude") == 1
    about_claude = [record for record in caplog.records if "laude" in record.getMessage()]
    assert len(about_claude) == 1 and "restart" in about_claude[0].getMessage()
    assert "secret" not in caplog.text


async def starts_over_time(rig, monkeypatch, hours, cli="claude"):
    """When checks start, in hours, if a request and a finished job come every 5 minutes."""
    clock, starts = [1000.0], []
    monkeypatch.setattr(usage_module, "monotonic", lambda: clock[0])
    for step in range(hours * 12):
        before = len(rig.launches)
        rig.usage.answer()
        rig.usage.job_ended(cli)
        while any(p.task is not None for p in rig.usage._programs.values()):
            await asyncio.sleep(0.005)
        starts += [step / 12] * rig.asked()[before:].count(cli)
        if len(starts) > 12:
            break   # far too many already
        clock[0] += 300
    return starts


UNPROVEN = {
    "too slow": None,
    "a line before it": "secret\n" + json.dumps({**CLAUDE, "num_turns": 1}),
    "JSON lines": json.dumps({"type": "system"}) + "\n" + json.dumps({**CLAUDE, "num_turns": 1}),
    "a list": json.dumps([{**CLAUDE, "num_turns": 1}]),
    "plain text": "You have used 30% of secret.",
    "nothing": "",
    "no num_turns": json.dumps({name: value for name, value in CLAUDE.items() if name != "num_turns"}),
    "num_turns null": json.dumps({**CLAUDE, "num_turns": None}),
}


@pytest.mark.parametrize("form", UNPROVEN)
async def test_claude_is_asked_once_a_day_after_3_answers_that_do_not_prove_to_be_free(
        rig, monkeypatch, caplog, tmp_path, form):
    monkeypatch.setattr("ftccad_server.launch.POLITE_S", 0.1)
    if UNPROVEN[form] is None:
        monkeypatch.setattr(usage_module, "ASK_S", 0.5)
        rig.mode("usage_hang", "claude")
    else:
        rig.says("claude", tmp_path / "claude", UNPROVEN[form])
    rig.usage._programs["codex"].never = True   # not what this is about
    starts = await starts_over_time(rig, monkeypatch, 60)
    assert [round(start, 2) for start in starts] == [0, 0.08, 0.17, 24.17, 48.17]
    assert caplog.text.count("once in 24 hours") == 1 and "secret" not in caplog.text


async def test_an_answer_that_was_free_starts_the_count_again(rig, monkeypatch, tmp_path):
    """Also one we can't read otherwise."""
    clock = [1000.0]
    monkeypatch.setattr(usage_module, "monotonic", lambda: clock[0])

    async def ask(content):
        rig.says("claude", tmp_path / "claude", content)
        before = rig.asked().count("claude")
        rig.usage.job_ended("claude")
        await rig.settled()
        return rig.asked().count("claude") - before

    free = json.dumps({**CLAUDE, "is_error": True})
    for content in ("", "", free, "", "", free, "", "", ""):
        assert await ask(content) == 1
    assert await ask(free) == 0
    clock[0] += 24 * 3600
    assert await ask(free) == 1
    assert await ask(json.dumps(CLAUDE)) == 1   # at the normal pace again
    assert rig.rows()["claude"]["limits"] == CLAUDE_LIMITS


async def test_a_claude_that_does_not_start_uses_nothing_and_is_not_counted(rig, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(rig.adapters["claude"], "usage_command", lambda: ["no-such-program-here"])
        for _ in range(5):
            rig.usage.job_ended("claude")
            await rig.settled()
    rig.usage.job_ended("claude")
    assert (await rig.settled())["claude"]["limits"] == CLAUDE_LIMITS


async def test_codex_is_asked_at_the_normal_pace_whatever_it_answers(rig, monkeypatch):
    rig.mode("usage_crash", "codex")
    rig.usage._programs["claude"].never = True
    assert len(await starts_over_time(rig, monkeypatch, 1, "codex")) == 12


@pytest.mark.parametrize("content", [
    "", "secret", "{", '"secret"', json.dumps({**CLAUDE, "result": "secret text"}), json.dumps({**CLAUDE, "result": None}),
    json.dumps({**CLAUDE, "is_error": True}), "[" * 100_000,
])
async def test_an_answer_of_claude_we_cannot_read_is_not_known(rig, tmp_path, caplog, content):
    rig.says("claude", tmp_path / "claude", content)
    rig.usage.job_ended("claude")
    assert (await rig.settled())["claude"] == NOTHING
    assert "secret" not in caplog.text


@pytest.mark.parametrize("lines", [
    ['{"id": 1, "error": {"code": -1, "message": "secret"}}'],
    ['{"id": 1, "result": {}}', '{"id": 2, "error": {"code": -1, "message": "secret"}}'],
    ['{"id": 1, "result": {}}', "secret", "5", '{"id": 2, "result": "secret"}'],
    ['{"id": 1, "result": {}}', '{"id": 2, "result": {"rateLimits": {"primary": {"usedPercent": "secret"}}}}'],
    ['{"id": 1, "result": {}}', "[" * 100_000, '{"id": 2, "result": {}}'],
])
async def test_an_answer_of_codex_we_cannot_read_is_not_known(rig, tmp_path, caplog, lines):
    rig.says("codex", tmp_path / "codex", "\n".join(lines))
    rig.usage.job_ended("codex")
    assert (await rig.settled())["codex"] == NOTHING
    assert "secret" not in caplog.text


async def test_other_messages_of_codex_are_passed_over(rig, tmp_path):
    """Also a question of its own that happens to have our number."""
    question = {"id": 2, "method": "approve", "params": {"rateLimits": {"primary": {"usedPercent": 99}}}}
    rig.says("codex", tmp_path / "codex", "\n".join(
        ["{\"id\": 1, \"result\": {}}", json.dumps(question), "null", "", "[1]", json.dumps(CODEX[-1])]))
    rig.usage.job_ended("codex")
    assert (await rig.settled())["codex"]["limits"] == CODEX_LIMITS


async def test_private_text_goes_nowhere(rig, tmp_path, caplog):
    caplog.set_level("DEBUG")
    private = "\n\nWhat's contributing to your usage?\n  50%  secret-project\nCurrent week (Opus): 99% used · secret"
    rig.says("claude", tmp_path / "claude", json.dumps(
        {**CLAUDE, "result": f"{WEEK}{private}", "session_id": "secret-session"}))
    rig.says("codex", tmp_path / "codex", "\n".join([
        json.dumps({"id": 1, "result": {"codexHome": "/secret"}}),
        json.dumps({"method": "account/updated", "params": {"accountId": "secret-account"}}),
        json.dumps({**CODEX[-1], "accountId": "secret-account"})]))
    rig.usage.answer()
    await rig.settled()
    rows = rig.usage.answer()
    assert [len(row["limits"]) for row in rows] == [1, 1]
    everything = repr(rows) + caplog.text + repr(vars(rig.usage)) + repr(rig.usage._programs)
    assert "secret" not in everything and "99" not in repr(rows)
    assert [r for r in caplog.records if r.name.startswith("ftccad_server")] == []   # nor do the numbers


async def test_an_unexpected_error_is_logged_without_its_text(rig, monkeypatch, caplog):
    def broken(*_):
        raise RuntimeError("secret account")

    monkeypatch.setattr(usage_module, "read_claude", broken)
    rig.usage.job_ended("claude")
    assert (await rig.settled())["claude"] == NOTHING
    assert "RuntimeError" in caplog.text and "secret" not in caplog.text
    monkeypatch.undo()
    rig.usage.job_ended("claude")   # and it goes on
    assert (await rig.settled())["claude"]["limits"] != []


async def test_close_ends_a_check_and_starts_no_other(rig, caplog):
    rig.mode("usage_hang")
    rig.usage.answer()
    while len(rig.launches) < 2:
        await asyncio.sleep(0.01)
    rig.usage.job_ended("claude")
    began = time.monotonic()
    await rig.usage.close()
    assert time.monotonic() - began < 5
    assert not any(running(process) for process in rig.launches)
    rig.usage.answer()
    rig.usage.job_ended("claude")
    await asyncio.sleep(0.05)
    assert len(rig.launches) == 2 and caplog.text == ""


async def test_close_right_after_a_check_was_started(rig):
    rig.usage.answer()
    await rig.usage.close()
    assert not any(running(process) for process in rig.launches)


class NeverStarts:
    """A launcher that hangs. The real one on the Jetson goes through `sudo`."""

    def __init__(self):
        self.started, self.cancelled = 0, 0

    async def __call__(self, job_id, cli, argv, env):
        self.started += 1
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.cancelled += 1
            raise


async def test_a_start_that_hangs_counts_in_the_20_seconds(monkeypatch, caplog):
    monkeypatch.setattr(usage_module, "ASK_S", 0.1)
    launcher = NeverStarts()
    usage = Usage(fake_adapters("plate", 1), load_models(), launcher)
    usage.answer()
    async with asyncio.timeout(3):
        while any(p.task is not None for p in usage._programs.values()):
            await asyncio.sleep(0.01)
    assert (launcher.started, launcher.cancelled) == (2, 2)
    assert caplog.text.count("it did not answer in time") == 2
    await usage.close()


async def test_close_ends_a_start_that_hangs(caplog):
    launcher = NeverStarts()
    usage = Usage(fake_adapters("plate", 1), load_models(), launcher)
    usage.answer()
    await asyncio.sleep(0.01)
    began = time.monotonic()
    await asyncio.wait_for(usage.close(), 3)
    assert time.monotonic() - began < 1 and (launcher.started, launcher.cancelled) == (2, 2)
    assert caplog.text == ""


async def test_close_does_not_wait_for_a_program_that_cannot_be_stopped(rig, monkeypatch):
    assert usage_module.CLOSE_S == 5
    monkeypatch.setattr(usage_module, "CLOSE_S", 0.2)
    rig.mode("usage_hang")
    rig.usage.answer()
    while len(rig.launches) < 2:
        await asyncio.sleep(0.01)
    stops = [process.stop for process in rig.launches]

    async def hangs():
        await asyncio.Event().wait()

    for process in rig.launches:
        process.stop = hangs
    began = time.monotonic()
    try:
        await asyncio.wait_for(rig.usage.close(), 3)
        assert time.monotonic() - began < 1
    finally:
        for process, stop in zip(rig.launches, stops):
            process.stop = stop
            await stop()


# ---- for FTC CAD's share: every answer handed on, and a reading that is new ----

async def test_every_answer_is_handed_on_with_its_time(rig, tmp_path, monkeypatch):
    """Its time is when the check started: what it read is from then or later."""
    rig.says("claude", tmp_path / "claude", None)
    rig.usage.job_ended("claude")
    while not rig.launches:
        await asyncio.sleep(0.01)
    monkeypatch.setattr(usage_module, "_now", lambda: NOW + timedelta(seconds=10))
    rig.says("claude", tmp_path / "claude", json.dumps(CLAUDE))
    rows = await rig.settled()
    assert rows["claude"]["checked_at"] == "2026-12-17T20:10:10+00:00"
    assert rig.answers == [("claude", [Limit(**limit) for limit in CLAUDE_LIMITS], NOW)]
    rig.mode("usage_crash")   # a failed check hands on nothing
    rig.usage.job_ended("claude")
    rig.usage.job_ended("codex")
    await rig.settled()
    assert len(rig.answers) == 1
    rig.mode("usage_ok")
    rig.usage.job_ended("codex")
    await rig.settled()
    assert rig.answers[1:] == [("codex", [Limit(**limit) for limit in CODEX_LIMITS], NOW + timedelta(seconds=10))]


async def test_an_error_in_what_takes_the_answers_stops_nothing(rig, caplog):
    def broken(*_):
        raise RuntimeError("secret")

    rig.usage._on_answer = broken
    rig.usage.job_ended("claude")
    assert (await rig.settled())["claude"]["limits"] == CLAUDE_LIMITS
    assert "RuntimeError" in caplog.text and "secret" not in caplog.text


async def test_fresh_waits_for_a_check_that_started_after_it(rig, tmp_path):
    rig.says("claude", tmp_path / "claude", None)
    rig.usage.check_soon("claude")   # a check that started before
    while not rig.launches:
        await asyncio.sleep(0.01)
    fresh = asyncio.ensure_future(rig.usage.fresh("claude", 5))
    await asyncio.sleep(0.05)
    assert not fresh.done()
    rig.says("claude", tmp_path / "claude", json.dumps(CLAUDE))
    while not fresh.done():
        assert rig.asked().count("claude") <= 2
        await asyncio.sleep(0.01)
    assert rig.asked().count("claude") == 2 and len(rig.answers) == 2   # not the answer of the one before
    assert await fresh == [Limit(**limit) for limit in CLAUDE_LIMITS]
    assert await rig.usage.fresh("codex", 5) == [Limit(**limit) for limit in CODEX_LIMITS]   # none ran: one starts
    assert rig.asked().count("codex") == 1


async def test_fresh_gives_none_without_a_new_reading(rig, tmp_path, monkeypatch):
    rig.says("claude", tmp_path / "claude", None)
    began = time.monotonic()
    assert await rig.usage.fresh("claude", 0.3) is None   # not in time
    assert 0.3 <= time.monotonic() - began < 2
    rig.mode("usage_crash", "codex")
    assert await rig.usage.fresh("codex", 5) is None      # failed
    assert rig.answers == []
    assert not rig.usage._programs["claude"].waiters and not rig.usage._programs["codex"].waiters


async def test_check_soon_is_one_more_check_after_the_running_one(rig, tmp_path):
    rig.says("claude", tmp_path / "claude", None)
    for _ in range(3):
        rig.usage.check_soon("claude")
        await asyncio.sleep(0.02)
    assert rig.asked() == ["claude"]
    rig.says("claude", tmp_path / "claude", json.dumps(CLAUDE))
    await rig.settled()
    assert rig.asked() == ["claude", "claude"]


async def test_can_ask_is_false_after_asking_used_the_plan(rig, monkeypatch, tmp_path):
    assert rig.usage.can_ask("claude") and rig.usage.can_ask("codex")
    rig.says("claude", tmp_path / "claude", json.dumps({**CLAUDE, "num_turns": 1}))
    rig.usage.check_soon("claude")
    await rig.settled()
    assert not rig.usage.can_ask("claude") and rig.usage.can_ask("codex")
    began = time.monotonic()
    assert await rig.usage.fresh("claude", 5) is None and time.monotonic() - began < 1   # at once
    assert rig.asked() == ["claude"]


async def test_can_ask_is_false_in_the_once_a_day_pause(rig, monkeypatch, tmp_path):
    clock = [1000.0]
    monkeypatch.setattr(usage_module, "monotonic", lambda: clock[0])
    rig.says("claude", tmp_path / "claude", "")
    for _ in range(3):
        assert rig.usage.can_ask("claude")
        rig.usage.check_soon("claude")
        await rig.settled()
    assert not rig.usage.can_ask("claude")
    assert await rig.usage.fresh("claude", 5) is None
    clock[0] += 24 * 3600
    assert rig.usage.can_ask("claude")


async def test_close_answers_fresh_at_once(rig):
    rig.mode("usage_hang")
    fresh = asyncio.ensure_future(rig.usage.fresh("claude", 20))
    while not rig.launches:
        await asyncio.sleep(0.01)
    began = time.monotonic()
    await rig.usage.close()
    assert await fresh is None and time.monotonic() - began < 6


async def test_fresh_since_takes_the_check_that_runs_if_it_started_then_or_later(rig, tmp_path):
    rig.says("claude", tmp_path / "claude", None)
    rig.usage.check_soon("claude")      # started at NOW
    while not rig.launches:
        await asyncio.sleep(0.01)
    later = asyncio.ensure_future(rig.usage.fresh("claude", 5, since=NOW + timedelta(seconds=1)))   # too old: a new one
    running = asyncio.ensure_future(rig.usage.fresh("claude", 5, since=NOW))
    await asyncio.sleep(0.05)
    assert not running.done() and not later.done()
    rig.says("claude", tmp_path / "claude", json.dumps(CLAUDE))
    assert await running == [Limit(**limit) for limit in CLAUDE_LIMITS]
    assert await later == [Limit(**limit) for limit in CLAUDE_LIMITS]
    await rig.settled()
    assert rig.asked().count("claude") == 2


async def test_a_job_starts_on_the_answer_of_a_check_that_was_already_running(rig, store, tmp_path):
    """Ruling K: the model list opened (GET /usage started a check), then Send. No second check."""
    share = Share(store, rig.usage, now=lambda: NOW + timedelta(seconds=3))
    rig.usage._on_answer = share.answer
    try:
        rig.says("claude", tmp_path / "claude", None)
        rig.usage.answer()
        while "claude" not in rig.asked():
            await asyncio.sleep(0.01)
        before = asyncio.ensure_future(share.before_job("claude", "claude-opus-5-5"))
        await asyncio.sleep(0.05)
        assert not before.done()
        rig.says("claude", tmp_path / "claude", json.dumps(CLAUDE))
        assert await before is None
        await rig.settled()
        assert rig.asked().count("claude") == 1
        assert share._plans["claude"].book.last_reading() == (NOW, True)
        assert FRESH_S == 300
    finally:
        await share.close()
