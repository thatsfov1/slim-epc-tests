import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from main import app
from epc import api
from epc.api import get_repo
from epc.db import EPCRepository
from epc.models import (
    AddBearerRequest,
    AttachUERequest,
    BearerConfig,
    StartTrafficRequest,
    ThroughputStats,
    UEState,
)



@pytest.fixture
def test_client(repo):
    app.dependency_overrides[get_repo] = lambda: repo
    client = TestClient(app)
    yield client
    app.dependency_overrides.clear()


class FakeTrafficManager:
    def __init__(self, running=False):
        self.running = running

    def is_running(self, ue_id, bearer_id):
        return self.running

    def stop(self, ue_id, bearer_id):
        pass

    def stop_all(self):
        pass


# ============================================================
# WARSTWA 1: MODELS - walidacja i normalizacja danych
# ============================================================

def test_model_start_traffic_converts_mbps_to_target_bps():
    request = StartTrafficRequest(protocol="tcp", Mbps=1.5)

    assert request.target_bps() == 1_500_000


def test_model_start_traffic_requires_exactly_one_unit():
    with pytest.raises(ValidationError):
        StartTrafficRequest(protocol="tcp", Mbps=1, kbps=1000)

    with pytest.raises(ValidationError):
        StartTrafficRequest(protocol="tcp")


def test_model_rejects_invalid_ids_and_protocol():
    with pytest.raises(ValidationError):
        AttachUERequest(ue_id=0)

    with pytest.raises(ValidationError):
        AddBearerRequest(bearer_id=10)

    with pytest.raises(ValidationError):
        BearerConfig(bearer_id=1, protocol="icmp")


def test_model_ue_state_replaces_none_collections_with_empty_dicts():
    state = UEState(ue_id=10, bearers=None, stats=None)

    assert state.bearers == {}
    assert state.stats == {}


# ============================================================
# WARSTWA 2: REPOSITORY - SQLite, stan i reguły domenowe
# ============================================================

def test_repository_attach_creates_default_bearer_9(repo):
    repo.attach_ue(10)

    ue = repo.get_ue(10)

    assert ue.ue_id == 10
    assert 9 in ue.bearers
    assert ue.bearers[9].bearer_id == 9
    assert ue.bearers[9].active is False


def test_repository_cannot_delete_default_bearer_9(repo):
    repo.attach_ue(10)

    with pytest.raises(ValueError, match="Cannot remove default bearer"):
        repo.delete_bearer(10, 9)

    ue = repo.get_ue(10)
    assert 9 in ue.bearers


def test_repository_delete_bearer_removes_related_stats(repo):
    repo.attach_ue(10)
    repo.add_bearer(10, 1)
    repo.update_stats(
        10,
        ThroughputStats(
            bearer_id=1,
            ue_id=10,
            bytes_tx=1000,
            bytes_rx=2000,
            protocol="udp",
            target_bps=8000,
        ),
    )

    before_delete = repo.get_ue(10)
    assert 1 in before_delete.bearers
    assert 1 in before_delete.stats

    repo.delete_bearer(10, 1)

    after_delete = repo.get_ue(10)
    assert 1 not in after_delete.bearers
    assert 1 not in after_delete.stats
    assert 9 in after_delete.bearers


def test_repository_reset_all_clears_all_ues(repo):
    repo.attach_ue(10)
    repo.attach_ue(20)

    assert list(repo.list_ues()) == [10, 20]

    repo.reset_all()

    assert list(repo.list_ues()) == []


# ============================================================
# WARSTWA 3: ENDPOINT UNIT LOGIC - bez HTTP, bez TestClient
# Bezpośrednie wywołania funkcji z epc/api.py i sprawdzanie gałęzi logiki
# ============================================================

def test_endpoint_unit_attach_duplicate_maps_value_error_to_http_400(repo):
    api.attach_ue(AttachUERequest(ue_id=10), repo)

    with pytest.raises(HTTPException) as exc_info:
        api.attach_ue(AttachUERequest(ue_id=10), repo)

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "UE already attached"


def test_endpoint_unit_get_traffic_stats_without_stats_returns_zero_response(repo, monkeypatch):
    monkeypatch.setattr(api, "get_traffic_manager", lambda repo: FakeTrafficManager())
    repo.attach_ue(10)

    response = api.get_traffic_stats(10, 9, repo)

    assert response.ue_id == 10
    assert response.bearer_id == 9
    assert response.protocol is None
    assert response.target_bps is None
    assert response.tx_bps == 0
    assert response.rx_bps == 0
    assert response.duration == 0


def test_endpoint_unit_stats_aggregates_known_throughput(repo, monkeypatch):
    monkeypatch.setattr(api, "get_traffic_manager", lambda repo: FakeTrafficManager(running=False))
    repo.attach_ue(10)
    repo.update_stats(
        10,
        ThroughputStats(
            bearer_id=9,
            ue_id=10,
            bytes_tx=1000,
            bytes_rx=500,
            start_ts=100.0,
            last_update_ts=101.0,
            protocol="tcp",
            target_bps=8000,
        ),
    )

    response = api.get_ues_stats(repo, include_details=True)

    assert response.scope == "all"
    assert response.ue_count == 1
    assert response.bearer_count == 1
    assert response.total_tx_bps == 8000
    assert response.total_rx_bps == 4000
    assert response.details == {"10": {"9": 8000}}


# ============================================================
# WARSTWA 4: API CONTRACT - TestClient, HTTP statusy, JSON i routing
# ============================================================

def test_api_contract_attach_and_get_ue_json_shape(test_client):
    response = test_client.post("/ues", json={"ue_id": 10})

    assert response.status_code == 200
    assert response.json() == {"status": "attached", "ue_id": 10}

    response = test_client.get("/ues/10")

    assert response.status_code == 200
    body = response.json()
    assert body["ue_id"] == 10
    assert "9" in body["bearers"]


def test_api_contract_invalid_ue_id_returns_422(test_client):
    response = test_client.post("/ues", json={"ue_id": 101})

    assert response.status_code == 422


def test_api_contract_delete_default_bearer_returns_400(test_client):
    test_client.post("/ues", json={"ue_id": 10})

    response = test_client.delete("/ues/10/bearers/9")

    assert response.status_code == 400
    assert response.json()["detail"] == "Cannot remove default bearer"


def test_api_contract_ues_stats_route_is_not_treated_as_ue_id(test_client):
    response = test_client.get("/ues/stats")

    assert response.status_code == 200
    assert response.json() == {
        "scope": "all",
        "ue_count": 0,
        "bearer_count": 0,
        "total_tx_bps": 0,
        "total_rx_bps": 0,
        "details": None,
    }