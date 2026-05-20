import sqlite3
import tempfile
import os
import pytest
from pydantic import ValidationError
from epc.models import StartTrafficRequest
from epc.db import EPCRepository

# test models

def test_start_traffic_request_target_bps_rounding():
    mbps_value = 0.0000001
    request = StartTrafficRequest(protocol="tcp", Mbps=mbps_value)

    result_bps = request.target_bps()

    assert result_bps == 0

def test_start_traffic_request_validation_bypass():
    request = StartTrafficRequest.model_construct(
        protocol="udp", 
        Mbps=1.0, 
        kbps=1000.0
    )

    result_bps = request.target_bps()

    assert result_bps == 1_000_000

# test repo

def test_repo_corrupted_json_survival():
    fd, temp_db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)

    try:
        repo = EPCRepository(db_path=temp_db_path)
        ue_id = 1

        with sqlite3.connect(temp_db_path) as conn:
            conn.execute(
                "INSERT INTO ue_state (ue_id, data) VALUES (?, ?)",
                (ue_id, '{"wrong": "schema", "no": "ue_id_here"}')
            )

        with pytest.raises(ValidationError):
            repo.get_ue(ue_id)

    finally:
        if os.path.exists(temp_db_path):
            os.remove(temp_db_path)

def test_repo_zombie_default_bearer_handling():
    fd, temp_db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    
    try:
        repo = EPCRepository(db_path=temp_db_path)
        ue_id = 1
        
        with sqlite3.connect(temp_db_path) as conn:
            conn.execute(
                "INSERT INTO ue_state (ue_id, data) VALUES (?, ?)",
                (ue_id, '{"ue_id": 1, "bearers": {}, "stats": {}}')
            )
            
        ue = repo.get_ue(ue_id)
        assert ue.ue_id == 1
        assert 9 not in ue.bearers
        
        with pytest.raises(ValueError, match="Cannot remove default bearer"):
            repo.delete_bearer(ue_id, 9)
            
    finally:
        if os.path.exists(temp_db_path):
            os.remove(temp_db_path)

# test endpoint logic 

