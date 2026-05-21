import pytest 

from epc.db import EPCRepository

@pytest.fixture
def repo(tmp_path):
    db_path = tmp_path / "test_epc.db"
    return EPCRepository(db_path=str(db_path))