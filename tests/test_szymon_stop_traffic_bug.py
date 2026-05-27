import time

import pytest
from fastapi.testclient import TestClient

from main import app
from epc.api import get_repo
from epc.db import EPCRepository


@pytest.fixture
def test_repo(tmp_path):
    db_path = tmp_path / "test_epc.db"
    return EPCRepository(str(db_path))


@pytest.fixture
def test_client(test_repo):
    app.dependency_overrides[get_repo] = lambda: test_repo

    client = TestClient(app)
    yield client

    app.dependency_overrides.clear()


# ============================================================
# WARSTWA 4: API CONTRACT / TEST INTEGRACYJNY
# Scenariusz defektu:
# Stop traffic powinien zatrzymać ruch i wyzerować statystyki bearera oraz UE.
# ============================================================

def test_stop_traffic_clears_bearer_and_ue_statistics_scenario(test_client):
    # Arrange - podłącz UE
    response = test_client.post("/ues", json={"ue_id": 10})
    assert response.status_code == 200

    # Arrange - dodaj dedykowany bearer
    response = test_client.post("/ues/10/bearers", json={"bearer_id": 1})
    assert response.status_code == 200

    # Act - uruchom ruch na bearerze
    response = test_client.post(
        "/ues/10/bearers/1/traffic",
        json={
            "protocol": "udp",
            "Mbps": 25
        },
    )
    assert response.status_code == 200

    # Czekamy, żeby generator zdążył naliczyć statystyki
    time.sleep(1.3)

    # Assert - przed zatrzymaniem ruch powinien mieć dodatnie statystyki
    response = test_client.get("/ues/10/bearers/1/traffic")
    assert response.status_code == 200

    stats_before_stop = response.json()

    assert stats_before_stop["tx_bps"] > 0
    assert stats_before_stop["rx_bps"] > 0

    # Act - zatrzymaj ruch
    response = test_client.delete("/ues/10/bearers/1/traffic")
    assert response.status_code == 200

    # Assert - po zatrzymaniu ruchu statystyki bearera powinny być wyzerowane
    response = test_client.get("/ues/10/bearers/1/traffic")
    assert response.status_code == 200

    bearer_stats_after_stop = response.json()

    assert bearer_stats_after_stop["tx_bps"] == 0
    assert bearer_stats_after_stop["rx_bps"] == 0
    assert bearer_stats_after_stop["duration"] == 0

    # Assert - statystyki zagregowane dla UE też powinny być wyzerowane
    response = test_client.get("/ues/stats?ue_id=10")
    assert response.status_code == 200

    ue_stats_after_stop = response.json()

    assert ue_stats_after_stop["total_tx_bps"] == 0
    assert ue_stats_after_stop["total_rx_bps"] == 0

    # Assert - bearer powinien nadal istnieć, ale ma być nieaktywny
    response = test_client.get("/ues/10")
    assert response.status_code == 200

    ue_state = response.json()

    assert "1" in ue_state["bearers"]
    assert ue_state["bearers"]["1"]["active"] is False