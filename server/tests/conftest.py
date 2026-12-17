import pytest

from ftccad_server.store import Store


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "data" / "ftccad.db"


@pytest.fixture
def store(db_path):
    return Store(db_path)
