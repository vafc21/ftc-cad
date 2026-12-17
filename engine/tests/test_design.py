import pytest
from build123d import Box, Compound

from ftccad_engine.design import Design, DesignError, build_design, to_compound
from designs import PLATE


def with_build(body: str, header: str = "") -> str:
    """A valid design whose build() is replaced by `body` (indented lines)."""
    head = PLATE.split("def build")[0]
    return head + header + "def build(s):\n" + body


@pytest.mark.parametrize("source,kind", [
    ("def build(s:", "syntax"),
    ("x = 1", "format"),
    (PLATE.replace('"extended"', '"other"'), "format"),
    (PLATE.replace('return {"plate": plate}', "return {}"), "empty"),
    (PLATE.replace('s["width"]', 's["wdith"]'), "build"),
])
def test_bad_designs(source, kind):
    with pytest.raises(DesignError) as e:
        build_design(source)
    assert e.value.kind == kind


def test_build_error_has_line_number_and_names_missing_key():
    with pytest.raises(DesignError) as e:
        build_design(PLATE.replace('s["width"]', 's["wdith"]'))
    assert e.value.line == 6
    assert "wdith" in e.value.message
    assert "Traceback" not in e.value.message


def test_syntax_error_has_line_number():
    with pytest.raises(DesignError) as e:
        build_design("SIZES = {}\nx = (\n")
    assert e.value.kind == "syntax" and e.value.line is not None


def test_error_deep_in_build123d_reports_design_line():
    source = with_build('    a = 1\n    return {"p": Box(-1, 2, 3)}\n')
    with pytest.raises(DesignError) as e:
        build_design(source)
    assert e.value.kind == "build"
    assert e.value.line == source.splitlines().index('    return {"p": Box(-1, 2, 3)}') + 1


def test_error_while_running_top_level_code_is_a_build_error():
    with pytest.raises(DesignError) as e:
        build_design("import build123d\nraise ValueError('nope')\n")
    assert (e.value.kind, e.value.line) == ("build", 2)
    assert "nope" in e.value.message


@pytest.mark.parametrize("raiser", ["raise SystemExit(3)", "def f(): return f()\n    f()", "raise MemoryError()"])
def test_anything_the_design_raises_becomes_a_build_error(raiser):
    with pytest.raises(DesignError) as e:
        build_design(with_build("    " + raiser + "\n"))
    assert e.value.kind == "build"
    assert e.value.message and "\n" not in e.value.message


def test_keyboard_interrupt_is_not_swallowed():
    with pytest.raises(KeyboardInterrupt):
        build_design(with_build("    raise KeyboardInterrupt()\n"))


def test_unknown_override_is_format_error():
    with pytest.raises(DesignError) as e:
        build_design(PLATE, {"nope": 1})
    assert e.value.kind == "format" and "nope" in e.value.message


def test_non_number_override_is_format_error():
    with pytest.raises(DesignError) as e:
        build_design(PLATE, {"hole": "big"})
    assert e.value.kind == "format"


def test_non_number_size_is_format_error():
    with pytest.raises(DesignError) as e:
        build_design(PLATE.replace('"hole": 5.0', '"hole": "5"'))
    assert e.value.kind == "format"


@pytest.mark.parametrize("name", ["1", "None", "2.5", '("a", "b")'])
def test_names_that_are_not_text_are_format_errors(name):
    for source in (
        PLATE.replace('"extended": {}', f'"extended": {{}}, {name}: {{}}'),
        PLATE.replace('"hole": 5.0', f'"hole": 5.0, {name}: 1.0'),
        PLATE.replace('{"plate": plate}', f"{{{name}: plate}}"),
    ):
        assert source != PLATE
        with pytest.raises(DesignError) as e:
            build_design(source)
        assert e.value.kind == "format"


def test_pose_name_that_is_not_text_is_named_in_the_message():
    with pytest.raises(DesignError) as e:
        build_design(PLATE.replace('"extended": {}', '"extended": {}, 1: {}'))
    assert e.value.message == "POSES entry 1 must have a text name."


def test_build_must_return_dict_of_shapes():
    for body in ('    return Box(1, 1, 1)\n', '    return {"a": 5}\n', '    return None\n'):
        with pytest.raises(DesignError) as e:
            build_design(with_build(body))
        assert e.value.kind == "format"


def test_part_without_volume_is_empty():
    from build123d import Rectangle
    with pytest.raises(DesignError) as e:
        build_design(with_build('    return {"flat": Rectangle(5, 5).face()}\n'))
    assert e.value.kind == "empty"


def test_invalid_geometry_is_invalid():
    # a bow-tie outline crosses itself, so the solid made from it is not valid geometry
    body = (
        '    bowtie = Face(Wire.make_polygon([(0, 0), (10, 10), (10, 0), (0, 10)], close=True))\n'
        '    return {"bad": Solid.extrude(bowtie, Vector(0, 0, 5))}\n'
    )
    with pytest.raises(DesignError) as e:
        build_design(with_build(body))
    assert e.value.kind == "invalid"
    assert "bad" in e.value.message


def test_plate_design_contents():
    d = build_design(PLATE)
    assert isinstance(d, Design)
    assert d.sizes["width"] == 60.0 and list(d.parts) == ["plate"]
    assert d.connections == [] and set(d.poses) == {"start", "extended"}


def test_size_override_changes_geometry():
    wide = build_design(PLATE, {"width": 100})
    assert wide.sizes["width"] == 100.0
    assert wide.parts["plate"].bounding_box().size.X == pytest.approx(100)


def test_design_does_not_leak_between_builds():
    build_design(PLATE, {"width": 100})
    assert build_design(PLATE).sizes["width"] == 60.0


def test_to_compound_labels_children_with_part_names():
    two = with_build('    return {"a": Box(1, 1, 1), "b": Pos(5, 0, 0) * Box(1, 1, 1)}\n')
    d = build_design(two)
    c = to_compound(d)
    assert isinstance(c, Compound)
    assert [ch.label for ch in c.children] == ["a", "b"]
    assert d.parts["a"].label == ""  # the design's own shapes are not relabelled
