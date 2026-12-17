from pathlib import Path

import pytest

from ftccad_server.admin import main
from ftccad_server.store import Store


@pytest.fixture
def env(tmp_path):
    return {"FTCCAD_DATA_DIR": str(tmp_path / "data")}  # no public host on purpose


def run(args, env, capsys):
    code = main(args, env)
    out = capsys.readouterr()
    return code, out.out, out.err


def test_add_laptop_prints_the_key_once_and_it_works(env, capsys):
    code, out, err = run(["add-laptop", "desk"], env, capsys)
    assert code == 0 and err == ""
    lines = [line for line in out.splitlines() if line.strip()]
    assert len(lines) == 2
    assert "won't be shown again" in lines[1]
    key = lines[0].split()[-1]
    assert out.count(key) == 1
    assert Store(Path(env["FTCCAD_DATA_DIR"]) / "ftccad.db").laptop_for_key(key) is not None


def test_adding_an_active_name_again_is_refused(env, capsys):
    run(["add-laptop", "desk"], env, capsys)
    code, out, err = run(["add-laptop", "desk"], env, capsys)
    assert code == 1 and out == ""
    assert "already" in err and "Traceback" not in err


def test_remove_laptop_stops_its_key_and_frees_the_name(env, capsys):
    _, out, _ = run(["add-laptop", "desk"], env, capsys)
    key = out.splitlines()[0].split()[-1]
    code, out, _ = run(["remove-laptop", "desk"], env, capsys)
    assert code == 0 and "Removed" in out
    assert Store(Path(env["FTCCAD_DATA_DIR"]) / "ftccad.db").laptop_for_key(key) is None
    assert run(["add-laptop", "desk"], env, capsys)[0] == 0


def test_removing_an_unknown_laptop_says_so(env, capsys):
    code, out, err = run(["remove-laptop", "ghost"], env, capsys)
    assert code == 1 and "ghost" in err and "Traceback" not in err


def test_missing_data_dir_is_a_plain_message(capsys):
    code, out, err = run(["add-laptop", "desk"], {}, capsys)
    assert code == 1 and "FTCCAD_DATA_DIR" in err and "Traceback" not in err


def test_unusable_data_dir_is_a_plain_message(tmp_path, capsys):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    code, out, err = run(["add-laptop", "desk"], {"FTCCAD_DATA_DIR": str(blocker / "sub")}, capsys)
    assert code == 1 and err.strip() and "Traceback" not in err


def test_unknown_command_is_refused(env, capsys):
    with pytest.raises(SystemExit) as stop:
        main(["explode"], env)
    assert stop.value.code == 2
