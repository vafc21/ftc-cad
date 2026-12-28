"""What a vendor sends is checked before it is kept: a STEP file as it is, or a zip with STEP files in it."""
import hashlib
import io
import struct
import zipfile

import pytest

from ftccad_server import files as files_module
from ftccad_server import part_files
from ftccad_server.part_files import NotStep, TooBig, steps_in

STEP = b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\n#1=CARTESIAN_POINT('',(0.,0.,0.));\nENDSEC;\nEND-ISO-10303-21;\n"
OTHER = STEP.replace(b"0.,0.,0.", b"1.,2.,3.")


def zipped(*entries, compression=zipfile.ZIP_DEFLATED) -> bytes:
    """A zip of (name, bytes) entries, also with names the zipfile module itself would clean."""
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", compression) as archive:
        for name, content in entries:
            info = zipfile.ZipInfo("x")
            info.filename = name
            info.compress_type = compression
            archive.writestr(info, content)
    return data.getvalue()


@pytest.fixture
def read(tmp_path):
    def read(data: bytes, name="1120-0011-0288.zip"):
        path = tmp_path / "download"
        path.write_bytes(data)
        return [(step.name, step.sha256, step.size, b"".join(step.chunks())) for step in steps_in(path, name)]
    return read


def one(name, content=STEP):
    return (name, hashlib.sha256(content).hexdigest(), len(content), content)


def test_a_plain_step_file_is_taken_as_it_is(read):
    assert read(STEP, "REV-31-1595.STEP") == [one("REV-31-1595.STEP")]
    assert read(b"\xef\xbb\xbf\r\n" + STEP, "a.STEP")[0][3] == b"\xef\xbb\xbf\r\n" + STEP   # its bytes stay


@pytest.mark.parametrize("junk", [b"", b"<!DOCTYPE html><html>Not found</html>", b"solid cube\nfacet normal 0 0 1",
                                  b"%PDF-1.7", b"PK", b"PK\x03\x04 broken", b"PK\x05\x06" + b"\0" * 18])
def test_anything_else_is_not_a_step(read, junk):
    with pytest.raises(NotStep):
        read(junk)


def test_only_the_step_files_of_a_zip_count(read):
    data = zipped(("read me.txt", b"hello"), ("1120-0011-0288.step", STEP), ("folder/", b""),
                  ("folder/Second.STP", OTHER), ("__MACOSX/._1120-0011-0288.step", b"mac"), ("x.sldprt", b"no"))
    assert read(data) == [one("1120-0011-0288.step"), one("Second.STP", OTHER)]


def test_the_same_file_twice_is_one(read):
    assert read(zipped(("a.step", STEP), ("copy/a.step", STEP))) == [one("a.step")]


@pytest.mark.parametrize("name, shown", [
    ("../../../etc/passwd.step", "passwd.step"), ("/etc/cron.d/x.step", "x.step"), ("C:\\Windows\\a.step", "a.step"),
    ("..\\..\\b.step", "b.step"), ("bad\x1b[31m\nname.step", "bad[31m name.step"),
    ("x" * 300 + ".step", "x" * 95 + ".step"), (".step", "1120-0011-0288.step"),
])
def test_a_name_in_a_zip_is_only_ever_shown(read, tmp_path, name, shown):
    before = set(tmp_path.rglob("*"))
    assert [step[0] for step in read(zipped((name, STEP)))] == [shown]
    assert set(tmp_path.rglob("*")) - before == {tmp_path / "download"}   # nothing is unpacked anywhere


def test_a_zip_without_a_step_file_is_refused(read):
    for data in (zipped(), zipped(("a.txt", STEP)), zipped(("a.step/", b""))):
        with pytest.raises(NotStep):
            read(data)


def test_a_zip_with_a_false_step_file_is_refused(read):
    with pytest.raises(NotStep):
        read(zipped(("good.step", STEP), ("bad.step", b"MZ\x90\0 a program")))


def test_a_bomb_is_refused_before_it_is_unpacked(read, monkeypatch):
    data = zipped(("bomb.step", STEP + b"\0" * 60_000_000))
    assert len(data) < 100_000
    monkeypatch.setattr(zipfile.ZipFile, "open", lambda *a, **k: pytest.fail("it was opened"))
    with pytest.raises(NotStep):
        read(data)


def test_step_text_that_packs_well_is_no_bomb(read):
    text = STEP + b"#2=CARTESIAN_POINT('',(0.,0.,0.));\n" * 100
    assert read(zipped(("a.step", text)))[0][2] == len(text)


def test_too_many_entries_are_refused(read, monkeypatch):
    monkeypatch.setattr(part_files, "MAX_ENTRIES", 3)
    with pytest.raises(NotStep):
        read(zipped(*[(f"{n}.txt", b"") for n in range(3)], ("a.step", STEP)))


def test_a_list_of_entries_too_long_to_read_is_refused_unread(read, monkeypatch):
    data = zipped(*[(f"{n}.txt", b"") for n in range(20)], ("a.step", STEP))
    monkeypatch.setattr(part_files, "MAX_DIRECTORY", 200)
    monkeypatch.setattr(zipfile, "ZipFile", lambda *a, **k: pytest.fail("the list was read"))
    with pytest.raises(NotStep):
        read(data)


def test_too_many_step_files_are_refused(read, monkeypatch):
    monkeypatch.setattr(part_files, "MAX_STEPS", 2)
    with pytest.raises(TooBig):
        read(zipped(*[(f"{n}.step", STEP + b"%d" % n) for n in range(3)]))


def test_step_files_over_the_stores_limit_are_refused(read, monkeypatch):
    monkeypatch.setattr(files_module, "MAX_FILE_BYTES", 2 * len(STEP) - 1)
    with pytest.raises(TooBig):
        read(zipped(("a.step", STEP), ("b.step", OTHER)))   # together
    assert len(read(zipped(("a.step", STEP)))) == 1
    with pytest.raises(TooBig):
        read(STEP * 2, "a.step")


def test_a_zip_that_lies_about_a_size_is_refused(read):
    data = zipped(("a.step", STEP * 50))
    real, false = struct.pack("<I", len(STEP) * 50), struct.pack("<I", len(STEP))
    assert data.count(real) == 2
    with pytest.raises(NotStep):
        read(data.replace(real, false))


def test_a_locked_zip_is_refused(read):
    data = bytearray(zipped(("a.step", STEP)))
    data[6] |= 1                                    # "encrypted" in the entry's own header
    data[data.index(b"PK\x01\x02") + 8] |= 1        # and in the list
    with pytest.raises(NotStep):
        read(bytes(data))


@pytest.mark.parametrize("compression", [zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA])
def test_unusual_compression_is_refused(read, compression):
    with pytest.raises(NotStep):
        read(zipped(("a.step", STEP), compression=compression))


def test_a_zip_cut_short_is_refused(read):
    data = zipped(("a.step", STEP * 50))
    for broken in (data[:-30], data[:60] + b"\xff" * 20 + data[80:]):
        with pytest.raises(NotStep):
            read(broken)


@pytest.mark.timeout(8)
def test_long_and_awkward_names_in_a_zip_are_read_in_time(read):
    name = "\u0315\u0300" * 15_000                       # 60 kB, the longest name a zip takes
    data = zipped(*[(f"{n}{name}.step", STEP + b"%d" % n) for n in range(14)])
    shown = [step[0] for step in read(data)]
    assert len(shown) == 14 and all(len(text) <= 100 and text.endswith(".step") for text in shown)


@pytest.mark.parametrize("comment", [0, 100, 65515, 65534, 65535])
def test_a_long_list_behind_a_short_one_is_refused_unread(read, monkeypatch, comment):
    """The end of the zip says "46 bytes of list", and the longer format's record before it says how long it really
    is: zipfile follows that one, wherever the comment puts it."""
    central = struct.pack("<4s4B4HL2L5H2L", b"PK\x01\x02", 20, 0, 20, 0, 0, 0, 0, 33, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0) + b"a"
    entries = 30_000
    size = len(central) * entries
    data = (central * entries + struct.pack("<4sQ2H2L4Q", b"PK\x06\x06", 44, 45, 45, 0, 0, entries, entries, size, 0)
            + struct.pack("<4sLQL", b"PK\x06\x07", 0, size, 1)
            + struct.pack("<4s4H2LH", b"PK\x05\x06", 0, 0, 1, 1, 46, 0, comment) + b"c" * comment)
    monkeypatch.setattr(zipfile, "ZipFile", lambda *a, **k: pytest.fail("the list was read"))
    with pytest.raises(NotStep):
        read(data)
