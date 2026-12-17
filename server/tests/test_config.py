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


@pytest.mark.parametrize("host", [
    "0.0.0.0", "::", "[::]", "", "  ", "*", "0", "0:0:0:0:0:0:0:0", "::ffff:0.0.0.0",
    "localhost", "my-jetson", "jetson.tail1234.ts.net",
    "192.168.1.20", "10.0.0.5", "172.16.0.1", "8.8.8.8", "169.254.1.1",
    "100.63.255.255", "100.128.0.0", "fd7a:115c:a1e1::1", "fe80::1", "::ffff:100.64.0.1",
])
def test_anything_but_a_tailscale_address_is_refused(host):
    with pytest.raises(ConfigError, match="tailscale ip -4"):
        Settings.from_env(GOOD | {"FTCCAD_PUBLIC_HOST": host})
    with pytest.raises(ConfigError, match="tailscale ip -4"):
        Settings(Path("/x"), host)  # the class itself refuses, not only the loader


@pytest.mark.parametrize("host,kept", [
    ("100.64.0.0", "100.64.0.0"), ("100.64.0.1", "100.64.0.1"),
    ("100.127.255.254", "100.127.255.254"), ("100.127.255.255", "100.127.255.255"),
    ("fd7a:115c:a1e0::1", "fd7a:115c:a1e0::1"),
    ("[fd7a:115c:a1e0:ab12::5]", "fd7a:115c:a1e0:ab12::5"),
    ("127.0.0.1", "127.0.0.1"), ("127.9.9.9", "127.9.9.9"), ("::1", "::1"), ("[::1]", "::1"),
    ("  100.101.102.103 ", "100.101.102.103"),
])
def test_tailscale_and_loopback_addresses_are_accepted_and_cleaned(host, kept):
    assert Settings(Path("/x"), host).public_host == kept
    assert Settings.from_env(GOOD | {"FTCCAD_PUBLIC_HOST": host}).public_host == kept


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
