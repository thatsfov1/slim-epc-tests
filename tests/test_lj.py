import pytest
from unittest.mock import MagicMock
from fastapi import HTTPException
from pydantic import ValidationError
from fastapi.testclient import TestClient

from epc import api
from epc.models import AttachUERequest, ThroughputStats, UEState, BearerConfig
from main import app
from epc.db import EPCRepository

# MODELE

@pytest.mark.parametrize("invalid_ue_id", [0, 101, -1])
def test_ue_state_rejects_invalid_ue_id(invalid_ue_id):
    with pytest.raises(ValidationError):
        UEState(ue_id = invalid_ue_id)


@pytest.mark.parametrize("attribute", ["bearers", "stats"])
def test_ue_state_converts_none_attribute_to_empty_dict(attribute):
    state = UEState(
        ue_id=1,
        **{attribute: None},
    )

    assert getattr(state, attribute) == {}


def test_ue_state_accepts_bearers_and_stats():
    bearer = BearerConfig(bearer_id=9, protocol="tcp", target_bps=1000, active=True)
    stats = ThroughputStats(
        bearer_id=9,
        ue_id=1,
        bytes_tx=100,
        bytes_rx=200,
        protocol="tcp",
        target_bps=1000,
    )

    state = UEState(
        ue_id=1,
        bearers={9: bearer},
        stats={9: stats},
    )

    assert state.bearers[9].bearer_id == 9
    assert state.bearers[9].protocol == "tcp"
    assert state.bearers[9].active is True
    assert state.stats[9].bytes_tx == 100
    assert state.stats[9].bytes_rx == 200

# REPO

def test_delete_bearer_removes_bearer_and_stats(repo):
    repo.attach_ue(1)
    repo.add_bearer(1, 8)

    repo.delete_bearer(1, 8)

    state = repo.get_ue(1)

    assert 8 not in state.bearers
    assert 8 not in state.stats

def test_attach_ue_raises_error_when_ue_already_exists(repo):
    repo.attach_ue(1)

    with pytest.raises(ValueError, match="UE already attached"):
        repo.attach_ue(1)

# API

def test_attach_ue_success():
    repo = MagicMock()
    response = api.attach_ue(
        body=AttachUERequest(ue_id=1),
        repo=repo,
    )

    assert response.status == "attached"
    assert response.ue_id == 1

    repo.attach_ue.assert_called_once_with(1)

def test_attach_ue_maps_value_error_to_http_400():
    repo = MagicMock()
    repo.attach_ue.side_effect = ValueError("UE already attached")

    with pytest.raises(HTTPException) as exc:
        api.attach_ue(
            body=AttachUERequest(ue_id=1),
            repo=repo,
        )

    assert exc.value.status_code == 400
    assert exc.value.detail == "UE already attached"

# TestClient 

@pytest.fixture
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "test_epc.db"
    repo = EPCRepository(db_path=str(db_path))

    traffic_manager = MagicMock()
    traffic_manager.is_running.return_value = False

    app.dependency_overrides[api.get_repo] = lambda: repo
    monkeypatch.setattr(api, "get_traffic_manager", lambda repo: traffic_manager)

    with TestClient(app) as test_client:
        yield test_client

    app.dependency_overrides.clear()


def test_attach_ue_contract_and_state_transition(client):
    response = client.post("/ues", json={"ue_id": 1})
    
    assert response.status_code == 200
    assert response.json() == {
        "status": "attached",
        "ue_id": 1,
    }

    response = client.get("/ues")

    assert response.status_code == 200
    assert response.json() == {"ues": [1]}

def test_attach_ue_invalid_body_returns_422(client):
    response = client.post("/ues", json={"ue_id": 101})

    assert response.status_code == 422