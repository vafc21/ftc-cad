import json
import typing
from pathlib import Path

import pytest
from pydantic import ValidationError

from ftccad_server import protocol
from ftccad_server.protocol import BadMessage, parse_client, parse_server

FIXTURES = Path(__file__).resolve().parents[2] / "protocol" / "fixtures"
CLIENT_TYPES = {"job.start", "job.stop", "job.dismiss", "tool.result"}
SERVER_TYPES = {"job.state", "job.text", "tool.call", "job.proposal", "error", "job.helper", "me"}


def fixture(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def fixture_files():
    return sorted(FIXTURES.glob("*.json"))


def parser_for(data):
    return parse_client if data["type"] in CLIENT_TYPES else parse_server


def type_names(union):
    """The `type` strings of a discriminated union of models."""
    members = typing.get_args(typing.get_args(union)[0])
    return {typing.get_args(m.model_fields["type"].annotation)[0] for m in members}


@pytest.mark.parametrize("path", fixture_files(), ids=lambda p: p.stem)
def test_every_fixture_round_trips(path):
    text = path.read_text(encoding="utf-8")
    data = json.loads(text)
    message = parser_for(data)(text)
    assert json.loads(protocol.dump(message)) == data


def test_every_message_type_has_a_fixture():
    in_code = type_names(protocol.ClientMessage) | type_names(protocol.ServerMessage)
    assert in_code == CLIENT_TYPES | SERVER_TYPES
    # a fixture is named for its type, with a suffix for variants: tool.result.run
    covered = {t for t in in_code if any(p.stem == t or p.stem.startswith(t + ".") for p in fixture_files())}
    assert covered == in_code, f"no fixture for {in_code - covered}"


def test_the_share_fixtures_say_why_in_a_fixed_form():
    assert parse_server(json.dumps(fixture("job.state.checking"))).state == "checking"
    refused = parse_server(json.dumps(fixture("job.state.refused")))
    assert refused.state == "failed"
    assert refused.refusal == protocol.Refusal(kind="share_unknown", cli="claude", share=50)
    assert parse_server(json.dumps(fixture("error.share"))).refusal == protocol.Refusal(
        kind="share_used", cli="claude", share=50, window="week", model="fable", used=52,
        resets_at="2026-12-21T14:00:00+00:00")
    assert parse_server(json.dumps(fixture("error"))).refusal is None


def test_job_start_fixture_has_the_awkward_characters():
    text = fixture("job.start")["message"]
    assert '"' in text and "\n" in text and "é" in text and "\U0001F916" in text


def test_picture_fixtures_hold_real_pngs():
    import base64
    for picture in fixture("tool.result.pictures")["pictures"]:
        assert base64.b64decode(picture["png_base64"]).startswith(b"\x89PNG\r\n\x1a\n")


def bad(data):
    with pytest.raises(BadMessage) as caught:
        parse_client(json.dumps(data))
    return str(caught.value)


def test_bad_json_and_unknown_types_raise_one_plain_error():
    for text in ["", "not json", "[]", "null", '{"type": "job.nope"}', "{}", "NaN"]:
        with pytest.raises(BadMessage):
            parse_client(text)
    with pytest.raises(BadMessage, match="not valid JSON"):
        parse_client("{oops")


def test_server_only_messages_are_refused_from_the_app():
    with pytest.raises(BadMessage):
        parse_client(json.dumps(fixture("job.state")))


@pytest.mark.parametrize("field,value", [
    ("project_id", "not-a-uuid"),
    ("project_id", "0B7E9C3A-52D1-4F8E-A6B4-7C2D9E1F3A85"),
    ("project_id", "0b7e9c3a-52d1-1f8e-a6b4-7c2d9e1f3a85"),  # not version 4
    ("base_version", 0),
    ("base_version", "3"),
    ("base_version", 3.5),
    ("base_version", True),
    ("effort", "low"),
    ("effort", "ultra"),
    ("message", 5),
    ("model", None),
])
def test_job_start_refuses_bad_values(field, value):
    data = fixture("job.start")
    data[field] = value
    bad(data)


def test_effort_accepts_each_allowed_value():
    for effort in ["medium", "high", "max"]:
        data = fixture("job.start")
        data["effort"] = effort
        assert parse_client(json.dumps(data)).effort == effort


def test_missing_field_is_refused():
    data = fixture("job.start")
    del data["message"]
    assert "message" in bad(data)


def test_unknown_extra_fields_are_dropped():
    data = fixture("job.stop")
    data["sneaky"] = {"a": 1}
    message = parse_client(json.dumps(data))
    assert "sneaky" not in json.loads(protocol.dump(message))


def test_unknown_fields_inside_a_report_are_dropped():
    data = fixture("tool.result.run")
    data["report"]["extra"] = 1
    data["report"]["parts"][0]["extra"] = "x"
    data["report"]["holes"][0]["extra"] = "x"
    dumped = json.loads(protocol.dump(parse_client(json.dumps(data))))
    assert dumped == fixture("tool.result.run")


@pytest.mark.parametrize("bad_number", ["NaN", "Infinity", "-Infinity", "1e999"])
def test_non_finite_numbers_in_a_report_are_refused(bad_number):
    for path in [("sizes", "plate_width"), ("total_size", 0), ("parts", 0, "volume"),
                 ("parts", 0, "size", 1), ("holes", 0, "diameter"), ("holes", 1, "center", 2),
                 ("holes", 0, "axis", 0), ("holes", 0, "depth")]:
        data = fixture("tool.result.run")
        target = data["report"]
        for step in path[:-1]:
            target = target[step]
        target[path[-1]] = "@@"
        text = json.dumps(data).replace('"@@"', bad_number)
        with pytest.raises(BadMessage):
            parse_client(text)


def test_report_with_wrong_shape_is_refused():
    for edit in [
        lambda r: r.update(total_size=[1.0, 2.0]),
        lambda r: r.update(connections="0"),
        lambda r: r.update(poses=[1]),
        lambda r: r.pop("holes"),
        lambda r: r["parts"][0].update(valid="yes"),
        lambda r: r["sizes"].update(w="wide"),
    ]:
        data = fixture("tool.result.run")
        edit(data["report"])
        bad(data)


def test_tool_result_consistency():
    run = fixture("tool.result.run")
    pictures = fixture("tool.result.pictures")
    error = fixture("tool.result.error")
    cases = [
        {**run, "ok": False},                                  # failed, but a report
        {**run, "error": error["error"]},                      # ok, with an error
        {**run, "pictures": pictures["pictures"]},             # ok, report and pictures
        {k: v for k, v in run.items() if k != "report"},       # ok, nothing
        {**error, "ok": True},                                 # ok, only an error
        {**error, "report": run["report"]},                    # failed, with a report
        {**error, "pictures": pictures["pictures"]},           # failed, with pictures
        {k: v for k, v in error.items() if k != "error"},      # failed, no error
    ]
    for case in cases:
        bad(case)


def test_tool_result_error_may_have_no_line():
    data = fixture("tool.result.error")
    del data["error"]["line"]
    assert parse_client(json.dumps(data)).error.line is None
    data["error"]["line"] = None
    assert parse_client(json.dumps(data)).error.line is None


def test_picture_view_must_be_known():
    data = fixture("tool.result.pictures")
    data["pictures"][0]["view"] = "back"
    bad(data)
    for view in ["iso", "front", "top", "right"]:
        data["pictures"][0]["view"] = view
        parse_client(json.dumps(data))


def test_job_text_reset_defaults_to_false():
    data = fixture("job.text")
    del data["reset"]
    assert parse_server(json.dumps(data)).reset is False
    assert parse_server(json.dumps(fixture("job.text.reset"))).reset is True


def test_tool_names_and_states_are_limited():
    call = fixture("tool.call")
    call["tool"] = "delete_everything"
    with pytest.raises(Exception):
        parse_server(json.dumps(call))
    state = fixture("job.state")
    state["state"] = "paused"
    with pytest.raises(Exception):
        parse_server(json.dumps(state))


def test_dump_leaves_out_none_and_is_valid_json():
    message = parse_server(json.dumps({**fixture("job.state"), "reason": None}))
    assert "reason" not in json.loads(protocol.dump(message))


def test_bad_message_text_is_short():
    data = fixture("tool.result.run")
    data["report"]["sizes"] = {"x" * 5000: "not a number"}
    assert len(bad(data)) <= 200


def test_ok_result_with_empty_pictures_is_invalid():
    data = fixture("tool.result.pictures")
    data["pictures"] = []
    bad(data)


def test_lone_surrogates_become_the_replacement_character_in_both_directions():
    from ftccad_server.protocol import JobProposal, JobText
    job, project = fixture("job.stop")["job_id"], fixture("job.state")["project_id"]
    assert JobText(job_id=job, text="a\ud83d b").text == "a\ufffd b"
    proposal = fixture("job.proposal")
    proposal["source"] = "x = 1  # \ud83d"
    assert JobProposal(**proposal).source == "x = 1  # \ufffd"
    assert parse_server(json.dumps(proposal)).source == "x = 1  # \ufffd"      # json escapes it as \ud83d
    start = fixture("job.start")
    start["message"] = "hi \ude00"
    message = parse_client(json.dumps(start))
    assert message.message == "hi \ufffd"
    protocol.dump(message).encode("utf-8")


def test_a_normal_emoji_is_unchanged():
    start = fixture("job.start")
    assert parse_client(json.dumps(start)).message == start["message"]
    assert "\U0001F916" in protocol.dump(parse_client(json.dumps(start)))


# Fields that are not free text: ids, fixed words. Everything else must clean a lone surrogate.
NOT_FREE_TEXT = {"type", "job_id", "call_id", "project_id", "tool", "state", "effort", "view", "person_id", "position"}
REFUSAL_WORDS = {"kind", "cli", "window"}   # fixed words of a refusal; an error's own `kind` is free text


def is_free_text(path):
    return path[-1] not in NOT_FREE_TEXT and not (path[:-1] == ("refusal",) and path[-1] in REFUSAL_WORDS)


def string_leaves(node, path=()):
    if isinstance(node, str):
        yield path
    elif isinstance(node, dict):
        for key, value in node.items():
            yield from string_leaves(value, path + (key,))
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from string_leaves(value, path + (i,))


def with_value(data, path, new):
    data = json.loads(json.dumps(data))
    target = data
    for step in path[:-1]:
        target = target[step]
    target[path[-1]] = new
    return data


def with_key_renamed(data, path, new):
    data = json.loads(json.dumps(data))
    target = data
    for step in path[:-1]:
        target = target[step]
    target[new] = target.pop(path[-1])
    return data


def surrogate_cases():
    for file in fixture_files():
        data = json.loads(file.read_text(encoding="utf-8"))
        for path in string_leaves(data):
            yield pytest.param(file.stem, data, path, id=f"{file.stem}:{'.'.join(map(str, path))}")


@pytest.mark.parametrize("name,data,path", list(surrogate_cases()))
def test_a_lone_surrogate_is_cleaned_in_every_free_text_field(name, data, path):
    old = data
    for step in path:
        old = old[step]
    broken = with_value(data, path, old + "\ud83d")
    try:
        message = parser_for(data)(json.dumps(broken))
    except (BadMessage, ValidationError):
        # only ids and fixed words may refuse it
        assert not is_free_text(path), f"{'.'.join(map(str, path))} refuses a lone surrogate"
        return
    assert is_free_text(path)
    dumped = protocol.dump(message)
    dumped.encode("utf-8")
    assert json.loads(dumped) == with_value(data, path, old + "\ufffd")


def test_names_in_sizes_are_cleaned_too():
    data = fixture("tool.result.run")
    broken = with_key_renamed(data, ("report", "sizes", "plate_width"), "plate\ud83d")
    message = parse_client(json.dumps(broken))
    assert "plate\ufffd" in message.report.sizes


def test_error_kind_allows_forty_characters_not_forty_one():
    data = fixture("tool.result.error")
    data["error"]["kind"] = "k" * 40
    assert parse_client(json.dumps(data)).error.kind == "k" * 40
    data["error"]["kind"] = "k" * 41
    bad(data)
    data["error"]["kind"] = "k" * 39 + "\ud83d"
    assert parse_client(json.dumps(data)).error.kind == "k" * 39 + "\ufffd"


def test_a_helper_message_is_bounded():
    helper = parse_server(json.dumps(fixture("job.helper")))
    assert isinstance(helper, protocol.JobHelper)
    assert (helper.number, helper.state, helper.tools) == (1, "working", ["read_design", "take_pictures"])
    for field, value in (("number", 0), ("state", "thinking"), ("task", "x" * (protocol.MAX_HELPER_TASK + 1)),
                         ("text", "x" * (protocol.MAX_HELPER_TEXT + 1)),
                         ("tools", ["read_design"] * (protocol.MAX_HELPER_TOOLS + 1)), ("tools", [5])):
        with pytest.raises(ValidationError):
            parse_server(json.dumps({**fixture("job.helper"), field: value}))
    assert (protocol.MAX_HELPER_TASK, protocol.MAX_HELPER_TEXT) == (200, 4000)
