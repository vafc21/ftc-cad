from pathlib import Path

import pytest

from ftccad_server.config import ConfigError, Settings, data_dir_from_env

GOOD = {"FTCCAD_DATA_DIR": "/srv/ftccad", "FTCCAD_PUBLIC_HOST": "100.101.102.103"}


def test_defaults():
    s = Settings.from_env(GOOD)
    assert s == Settings(Path("/srv/ftccad"), "100.101.102.103", 8787, 8788, 2, 1800)


def test_everything_can_be_set():
    s = Settings.from_env(GOOD | {
        "FTCCAD_PUBLIC_PORT": "9000", "FTCCAD_MCP_PORT": "9001",
        "FTCCAD_MAX_JOBS": "1", "FTCCAD_LAPTOP_WAIT_S": "60",
    })
    assert (s.public_port, s.mcp_port, s.max_jobs, s.laptop_wait_s) == (9000, 9001, 1, 60)


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "[::]", "", "  ", "*", "0:0:0:0:0:0:0:0"])
def test_listening_everywhere_is_refused(host):
    with pytest.raises(ConfigError, match="Tailscale"):
        Settings.from_env(GOOD | {"FTCCAD_PUBLIC_HOST": host})
    with pytest.raises(ConfigError, match="Tailscale"):
        Settings(Path("/x"), host)


def test_missing_host_is_refused():
    with pytest.raises(ConfigError, match="FTCCAD_PUBLIC_HOST"):
        Settings.from_env({"FTCCAD_DATA_DIR": "/srv/ftccad"})


def test_missing_data_dir_is_refused():
    with pytest.raises(ConfigError, match="FTCCAD_DATA_DIR"):
        Settings.from_env({"FTCCAD_PUBLIC_HOST": "100.1.1.1"})
    with pytest.raises(ConfigError, match="FTCCAD_DATA_DIR"):
        data_dir_from_env({})


def test_data_dir_needs_no_host():
    assert data_dir_from_env({"FTCCAD_DATA_DIR": "/srv/ftccad"}) == Path("/srv/ftccad")


@pytest.mark.parametrize("name,value", [
    ("FTCCAD_PUBLIC_PORT", "abc"), ("FTCCAD_PUBLIC_PORT", "0"), ("FTCCAD_MCP_PORT", "70000"),
    ("FTCCAD_MAX_JOBS", "0"), ("FTCCAD_LAPTOP_WAIT_S", "-5"),
])
def test_bad_numbers_name_the_setting(name, value):
    with pytest.raises(ConfigError, match=name):
        Settings.from_env(GOOD | {name: value})
