"""Finding the CAD file in what the user dropped: marked files, zips and gzips, also hostile ones."""
import errno
import gzip
import os
import struct
import zipfile

import pytest

from ftccad_engine import unpack
from ftccad_engine.assembly import ImportProblem
from ftccad_engine.unpack import open_source

STEP = b"ISO-10303-21;\nHEADER;\nENDSEC;\n"
STL = b"solid plate\n facet normal 0 0 1\n"


@pytest.fixture
def opened(tmp_path):
    """opened(bytes) writes them as the app does and opens them; the folder is tmp_path/out."""
    out = tmp_path / "out"
    out.mkdir()

    def open_bytes(data: bytes):
        path = tmp_path / "input.cad"
        path.write_bytes(data)
        return open_source(str(path), str(out))

    return open_bytes


def _zip(tmp_path, entries, method=zipfile.ZIP_DEFLATED) -> bytes:
    path = tmp_path / "made.zip"
    with zipfile.ZipFile(path, "w", method) as file:
        for name, data in entries:
            file.writestr(name, data)
    return path.read_bytes()


def _refusal(open_bytes, data: bytes) -> tuple[str, str]:
    with pytest.raises(ImportProblem) as problem:
        open_bytes(data)
    return problem.value.kind, problem.value.message


def _read(source) -> bytes:
    with open(source.path, "rb") as file:
        return file.read()


def test_a_plain_file_is_used_where_it_is(opened, tmp_path):
    source = opened(STEP)
    assert (source.kind, source.unit, source.path) == ("step", None, str(tmp_path / "input.cad"))
    assert os.listdir(tmp_path / "out") == []


def test_a_marked_file_gives_the_old_bytes_and_the_units(opened):
    source = opened(b"FTCCAD-UNITS in\n" + STL)
    assert (source.kind, source.unit, _read(source)) == ("stl", "in", STL)


def test_a_zip_with_one_cad_file_beside_others(opened, tmp_path):
    data = _zip(tmp_path, [("readme.txt", "hello"), ("drawings/plate.pdf", b"%PDF-1.7"), ("cad/Plate.STEP", STEP),
                           ("__MACOSX/cad/._Plate.STEP", STEP), ("cad/.hidden.step", STEP)])
    source = opened(data)
    assert (source.kind, source.unit, _read(source)) == ("step", None, STEP)
    assert os.listdir(tmp_path / "out") == ["unpacked"]  # its own name, not the zip's


def test_the_other_files_of_a_zip_are_named(opened, tmp_path):
    """The app says which of them it knows as CAD files: a robot that lacks a part must not look complete."""
    data = _zip(tmp_path, [("cad/arm.step", STEP), ("claw.step", b"\xef\xbb\xbf" + STEP), ("a/plate.STL", b"\0" * 85), ("read me.txt", "x"),
                           ("__MACOSX/._arm.step", b"x"), (".hidden.stl", b"x"), ("folder/", ""), ("bad\nname" + "x" * 99 + ".stl", b"x")])
    source = opened(data)
    assert (source.kind, source.beside) == ("step", ["claw.step", "plate.STL", "read me.txt", "bad?name" + "x" * 41 + "…" + "x" * 6 + ".stl"])
    assert opened(STEP).beside == [] and opened(gzip.compress(STEP)).beside == []


def test_a_marked_zip_keeps_the_units(opened, tmp_path):
    source = opened(b"FTCCAD-UNITS in\n" + _zip(tmp_path, [("a.stl", STL)]))
    assert (source.kind, source.unit, _read(source)) == ("stl", "in", STL)


def test_a_gzip_as_some_stpz_are(opened):
    source = opened(gzip.compress(STEP))
    assert (source.kind, _read(source)) == ("step", STEP)


def test_names_that_lead_out_of_the_folder_are_only_names(opened, tmp_path):
    source = opened(_zip(tmp_path, [("../../../outside.step", STEP)]))
    assert _read(source) == STEP
    assert os.path.dirname(source.path) == str(tmp_path / "out")
    assert not any("outside" in name for _, _, names in os.walk(tmp_path.parent) for name in names)


def test_several_cad_files_are_named_and_refused(opened, tmp_path):
    data = _zip(tmp_path, [("a/arm.step", STEP), ("b/claw.stl", STL)])
    assert _refusal(opened, data) == (
        "zip", "This zip holds 2 CAD files: arm.step, claw.stl. Unpack it and drop the ones you want.")
    many = _zip(tmp_path, [(f"p{i}.step", STEP) for i in range(9)])
    assert "9 CAD files: p0.step, p1.step, p2.step and 6 more." in _refusal(opened, many)[1]


def test_a_zip_without_a_cad_file_says_what_it_holds(opened, tmp_path):
    data = _zip(tmp_path, [("arm.SLDPRT", b"\xd0\xcf\x11\xe0"), ("arm2.sldprt", b"x"), ("a.pdf", b"%PDF"), ("noending", b"x")])
    assert _refusal(opened, data) == (
        "zip", "The app can't read any file in this zip. It holds .pdf and .sldprt files. "
               "Export a STEP file from the program they come from.")
    assert _refusal(opened, _zip(tmp_path, [("folder/", "")]))[1] == "This zip is empty."


def test_a_zip_in_a_zip_is_not_opened(opened, tmp_path):
    inner = _zip(tmp_path, [("a.step", STEP)])
    assert _refusal(opened, _zip(tmp_path, [("inner.zip", inner)]))[0] == "zip"
    assert _refusal(opened, gzip.compress(inner)) == ("zip", "The app can't read what is in this file.")
    assert _refusal(opened, gzip.compress(gzip.compress(STEP)))[0] == "zip"


def test_too_many_entries_are_refused_before_they_are_read(opened, tmp_path, monkeypatch):
    monkeypatch.setattr(unpack, "MAX_ENTRIES", 5)
    data = _zip(tmp_path, [(f"{i}.txt", b"x") for i in range(6)])
    monkeypatch.setattr(unpack.zipfile, "ZipFile", lambda *_: pytest.fail("the list of files was read"))
    assert _refusal(opened, data) == ("zip", "This zip holds more than 5 files. Unpack it and drop the CAD file.")


def test_a_file_that_grows_too_large_is_stopped(opened, tmp_path, monkeypatch):
    monkeypatch.setattr(unpack, "MAX_BYTES", 5000)
    big = STEP + os.urandom(6000)
    too_big = ("too_big", "The CAD file in this zip is over 500 MB, the largest the app takes.")
    assert _refusal(opened, _zip(tmp_path, [("a.step", big)])) == too_big
    assert _refusal(opened, gzip.compress(big)) == too_big
    # A zip that lies about it: the size in both of its lists says 10 bytes.
    data = bytearray(_zip(tmp_path, [("a.step", big)]))
    for head, at in ((b"PK\x03\x04", 22), (b"PK\x01\x02", 24)):
        struct.pack_into("<I", data, data.index(head) + at, 10)
    assert _refusal(opened, bytes(data))[0] in ("too_big", "damaged")
    assert os.listdir(tmp_path / "out") == [] or os.path.getsize(tmp_path / "out" / "unpacked") <= 5000


@pytest.mark.parametrize("pack", ["zip", "gzip"])
def test_a_bomb_is_refused_by_how_much_it_grows(opened, tmp_path, pack):
    bomb = STEP + b" " * 30_000_000
    data = _zip(tmp_path, [("a.step", bomb)]) if pack == "zip" else gzip.compress(bomb)
    assert _refusal(opened, data) == ("zip", "This file unpacks to far more than a CAD file would. The app won't open it.")
    assert not (tmp_path / "out" / "unpacked").exists() or (tmp_path / "out" / "unpacked").stat().st_size < 30_000_000


def test_a_locked_or_damaged_zip(opened, tmp_path):
    data = bytearray(_zip(tmp_path, [("a.step", STEP)]))
    for head, at in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        data[data.index(head) + at] |= 1  # encrypted
    assert _refusal(opened, bytes(data)) == (
        "zip", "This zip is locked with a password. Unpack it and drop the CAD file.")
    whole = _zip(tmp_path, [("a.step", STEP * 500)], zipfile.ZIP_STORED)
    damaged = ("damaged", "This zip can't be read. It may be damaged or only half copied.")
    assert _refusal(opened, whole[:-30]) == damaged
    changed = bytearray(whole)
    changed[5000] ^= 0xFF  # the checksum no longer fits
    assert _refusal(opened, bytes(changed)) == damaged
    assert _refusal(opened, gzip.compress(STEP * 500)[:-20]) == damaged


@pytest.mark.parametrize("method", [zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA])
def test_a_zip_damaged_in_the_middle_however_it_was_packed(opened, tmp_path, method):
    text = STEP + b"".join(b"#%d=CARTESIAN_POINT('',(%d.,%d.,0.));\n" % (i, i * 7919 % 9973, i * 31) for i in range(60_000))
    data = bytearray(_zip(tmp_path, [("arm.step", text)], method))
    assert _read(opened(bytes(data))) == text
    middle = len(data) // 2
    data[middle:middle + 400] = bytes(byte ^ 0xA5 for byte in data[middle:middle + 400])
    kind, message = _refusal(opened, bytes(data))
    assert kind == "damaged" and "zip" in message


@pytest.mark.parametrize("packed", [
    lambda tmp_path: _zip(tmp_path, [("arm.step", STEP)]),
    lambda tmp_path: gzip.compress(STEP),
])
def test_a_full_disk_is_not_told_as_a_damaged_zip(opened, tmp_path, monkeypatch, packed):
    data = packed(tmp_path)

    def full(*_):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(unpack, "_copy", full)
    with pytest.raises(OSError) as error:
        opened(data)
    assert error.value.errno == errno.ENOSPC


def test_a_3mf_is_a_zip_of_its_own_kind(opened, tmp_path):
    model = [("[Content_Types].xml", "<Types/>"), ("_rels/.rels", "<R/>"), ("3D/3dmodel.model", "<model/>")]
    data = _zip(tmp_path, model)
    source = opened(data)
    assert (source.kind, source.path) == ("3mf", str(tmp_path / "input.cad"))
    source = opened(_zip(tmp_path, [("part.3mf", data), ("readme.txt", "x")]))
    assert (source.kind, _read(source)) == ("3mf", data)
    bomb = _zip(tmp_path, [*model, ("3D/more.model", b" " * 30_000_000)])
    assert _refusal(opened, bomb)[0] == "zip"


def test_something_else(opened):
    assert _refusal(opened, b"\x89PNG\r\n") == ("not_cad", "This isn't a CAD file the app can read.")
