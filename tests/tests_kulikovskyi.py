import sqlite3
import tempfile
import os
import time
import pytest
from pydantic import ValidationError
from fastapi.testclient import TestClient
from main import app
from epc.api import get_repo
from epc.traffic import get_traffic_manager
from epc.db import EPCRepository
from epc.models import StartTrafficRequest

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

# baza danych jest mutowana nawet przy nieudanej próbie zmiany trafficu

def test_api_double_start_traffic_desync_bug():
    fd, temp_db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    test_repo = EPCRepository(db_path=temp_db_path)
    app.dependency_overrides[get_repo] = lambda: test_repo
    client = TestClient(app)

    try:
        client.post("/ues", json={"ue_id": 1})
        client.post("/ues/1/bearers", json={"bearer_id": 2})
        
        client.post("/ues/1/bearers/2/traffic", json={"protocol": "tcp", "Mbps": 10.0})
        time.sleep(1.1)
        
        resp_fail = client.post("/ues/1/bearers/2/traffic", json={"protocol": "tcp", "Mbps": 50.0})
        assert resp_fail.status_code == 400
        
        ue_data = client.get("/ues/1").json()
        assert ue_data["bearers"]["2"]["target_bps"] == 50_000_000
        
        time.sleep(1.1)
        stats = client.get("/ues/1/bearers/2/traffic").json()

        assert stats["target_bps"] == 50_000_000
        assert stats["tx_bps"] < 15_000_000
        
    finally:
        app.dependency_overrides.clear()
        if os.path.exists(temp_db_path):
            os.remove(temp_db_path)



def test_api_default_bearer_silent_kill_bug():
    fd, temp_db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    test_repo = EPCRepository(db_path=temp_db_path)
    app.dependency_overrides[get_repo] = lambda: test_repo
    client = TestClient(app)
    
    tm = get_traffic_manager(test_repo)

    try:
        client.post("/ues", json={"ue_id": 1})

        client.post("/ues/1/bearers/9/traffic", json={"protocol": "tcp", "Mbps": 1.0})
        
        assert tm.is_running(1, 9) is True
        

        resp = client.delete("/ues/1/bearers/9")
        assert resp.status_code == 400
        assert "Cannot remove default bearer" in resp.json()["detail"]

        assert tm.is_running(1, 9) is False
        
    finally:
        app.dependency_overrides.clear()
        tm.stop_all()
        if os.path.exists(temp_db_path):
            os.remove(temp_db_path)


# test integration

def test_e2e_phoenix_reset_clean_slate():
    fd, temp_db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    test_repo = EPCRepository(db_path=temp_db_path)
    app.dependency_overrides[get_repo] = lambda: test_repo
    client = TestClient(app)
    tm = get_traffic_manager(test_repo)

    try:
        client.post("/ues", json={"ue_id": 1})
        client.post("/ues/1/bearers/9/traffic", json={"protocol": "tcp", "Mbps": 1.0})
        time.sleep(1.1)

        client.post("/reset")

        stats = client.get("/ues/stats").json()
        assert stats["ue_count"] == 0
        assert stats["total_tx_bps"] == 0
        assert tm.is_running(1, 9) is False

    finally:
        app.dependency_overrides.clear()
        tm.stop_all()
        if os.path.exists(temp_db_path):
            os.remove(temp_db_path)

def test_e2e_multi_ue_crosstalk_isolation():
    fd, temp_db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    test_repo = EPCRepository(db_path=temp_db_path)
    app.dependency_overrides[get_repo] = lambda: test_repo
    client = TestClient(app)
    tm = get_traffic_manager(test_repo)

    try:
        client.post("/ues", json={"ue_id": 1})
        client.post("/ues/1/bearers/9/traffic", json={"protocol": "tcp", "Mbps": 50.0})

        client.post("/ues", json={"ue_id": 2})
        time.sleep(1.1)

        stats_ue2 = client.get("/ues/stats", params={"ue_id": 2}).json()

        assert stats_ue2["ue_count"] == 1
        assert stats_ue2["total_tx_bps"] == 0

    finally:
        app.dependency_overrides.clear()
        tm.stop_all()
        if os.path.exists(temp_db_path):
            os.remove(temp_db_path)