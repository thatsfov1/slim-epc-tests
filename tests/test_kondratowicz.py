import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from main import app
from epc import api
from epc.api import get_repo
from epc.db import EPCRepository
from epc.models import (
    BearerConfig,
    StartTrafficRequest,
    ThroughputStats,
)


@pytest.fixture
def test_client(repo, monkeypatch):
    app.dependency_overrides[get_repo] = lambda: repo

    fake_tm = FakeTrafficManager()
    monkeypatch.setattr(api, "get_traffic_manager", lambda repo: fake_tm)

    client = TestClient(app)
    yield client
    app.dependency_overrides.clear()


class FakeTrafficManager:
    def __init__(self):
        self.running = set()

    def is_running(self, ue_id, bearer_id):
        return (ue_id, bearer_id) in self.running

    def start(self, ue_id, bearer):
        key = (ue_id, bearer.bearer_id)
        if key in self.running:
            raise ValueError("Traffic already running")
        self.running.add(key)

    def stop(self, ue_id, bearer_id):
        self.running.discard((ue_id, bearer_id))

    def stop_all(self):
        self.running.clear()



# 1: MODELS


def test_model_start_traffic_converts_kbps_to_target_bps():
    request = StartTrafficRequest(protocol="udp", kbps=512)

    assert request.target_bps() == 512_000


def test_model_start_traffic_converts_bps_to_target_bps():
    request = StartTrafficRequest(protocol="tcp", bps=9000)

    assert request.target_bps() == 9000


def test_model_accepts_valid_protocols():
    tcp = StartTrafficRequest(protocol="tcp", Mbps=1)
    udp = StartTrafficRequest(protocol="udp", Mbps=1)

    assert tcp.protocol == "tcp"
    assert udp.protocol == "udp"


def test_model_rejects_invalid_protocol():
    with pytest.raises(ValidationError):
        StartTrafficRequest(protocol="icmp", Mbps=1)


#  2: REPOSITORY

def test_repository_detach_removes_ue(repo):
    repo.attach_ue(10)

    repo.detach_ue(10)

    assert list(repo.list_ues()) == []


def test_repository_update_bearer_persists_changes(repo):
    repo.attach_ue(10)

    updated = BearerConfig(
        bearer_id=9,
        protocol="tcp",
        target_bps=1000,
        active=True,
    )

    repo.update_bearer(10, updated)

    state = repo.get_ue(10)

    assert state.bearers[9].protocol == "tcp"
    assert state.bearers[9].target_bps == 1000
    assert state.bearers[9].active is True


def test_repository_update_stats_persists_changes(repo):
    repo.attach_ue(10)

    stats = ThroughputStats(
        bearer_id=9,
        ue_id=10,
        bytes_tx=123,
        bytes_rx=456,
        protocol="udp",
        target_bps=8000,
    )

    repo.update_stats(10, stats)

    state = repo.get_ue(10)

    assert state.stats[9].bytes_tx == 123
    assert state.stats[9].bytes_rx == 456
    assert state.stats[9].protocol == "udp"


def test_repository_list_ues_returns_sorted_order(repo):
    repo.attach_ue(20)
    repo.attach_ue(5)
    repo.attach_ue(10)

    assert list(repo.list_ues()) == [5, 10, 20]

# 3: ENDPOINT UNIT LOGIC

def test_endpoint_delete_missing_bearer_returns_http_400(repo, monkeypatch):
    monkeypatch.setattr(
        api,
        "get_traffic_manager",
        lambda repo: FakeTrafficManager(),
    )

    repo.attach_ue(10)

    with pytest.raises(HTTPException) as exc:
        api.delete_bearer(10, 1, repo)

    assert exc.value.status_code == 400
    assert exc.value.detail == "Bearer not found"


def test_endpoint_start_traffic_maps_tm_error_to_http_400(repo, monkeypatch):
    class FailingTM(FakeTrafficManager):
        def start(self, ue_id, bearer):
            raise ValueError("Traffic already running")

    monkeypatch.setattr(
        api,
        "get_traffic_manager",
        lambda repo: FailingTM(),
    )

    repo.attach_ue(10)

    body = StartTrafficRequest(protocol="tcp", Mbps=1)

    with pytest.raises(HTTPException) as exc:
        api.start_traffic(10, 9, body, repo)

    assert exc.value.status_code == 400
    assert exc.value.detail == "Traffic already running"


def test_endpoint_stop_traffic_sets_bearer_inactive(repo, monkeypatch):
    tm = FakeTrafficManager()
    tm.running.add((10, 9))

    monkeypatch.setattr(api, "get_traffic_manager", lambda repo: tm)

    repo.attach_ue(10)

    bearer = repo.get_ue(10).bearers[9]
    bearer.active = True
    repo.update_bearer(10, bearer)

    response = api.stop_traffic(10, 9, repo)

    updated = repo.get_ue(10)

    assert response.status == "traffic_stopped"
    assert updated.bearers[9].active is False
    assert tm.is_running(10, 9) is False


def test_endpoint_get_ues_stats_unknown_ue_returns_http_400(repo, monkeypatch):
    monkeypatch.setattr(
        api,
        "get_traffic_manager",
        lambda repo: FakeTrafficManager(),
    )

    with pytest.raises(HTTPException) as exc:
        api.get_ues_stats(repo, ue_id=999)

    assert exc.value.status_code == 400
    assert exc.value.detail == "UE not found"

# 4: API CONTRACT


def test_api_contract_get_unknown_ue_returns_400(test_client):
    response = test_client.get("/ues/999")

    assert response.status_code == 400
    assert response.json()["detail"] == "UE not found"


def test_api_contract_start_and_stop_traffic_flow(test_client):
    test_client.post("/ues", json={"ue_id": 10})

    start = test_client.post(
        "/ues/10/bearers/9/traffic",
        json={
            "protocol": "tcp",
            "Mbps": 2,
        },
    )

    assert start.status_code == 200
    assert start.json()["target_bps"] == 2_000_000

    stop = test_client.delete("/ues/10/bearers/9/traffic")

    assert stop.status_code == 200
    assert stop.json() == {
        "status": "traffic_stopped",
        "ue_id": 10,
        "bearer_id": 9,
    }


def test_api_contract_stats_for_specific_ue(test_client):
    test_client.post("/ues", json={"ue_id": 10})

    response = test_client.get("/ues/stats", params={"ue_id": 10})

    assert response.status_code == 200
    assert response.json()["scope"] == "ue:10"
    assert response.json()["ue_count"] == 1


def test_api_contract_reset_clears_state(test_client):
    test_client.post("/ues", json={"ue_id": 10})

    before = test_client.get("/ues")
    assert before.json() == {"ues": [10]}

    reset = test_client.post("/reset")

    assert reset.status_code == 200
    assert reset.json() == {"status": "reset"}

    after = test_client.get("/ues")

    assert after.status_code == 200
    assert after.json() == {"ues": []}