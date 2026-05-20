import os
import tempfile
import pytest
from fastapi.testclient import TestClient

from main import app
from epc.api import get_repo
from epc.db import EPCRepository

@pytest.fixture
def test_client():
    # 1. Tworzymy tymczasowy plik na bazę SQLite dla celów testowych
    fd, temp_db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    
    # 2. Tworzymy instancję repozytorium na tymczasowej bazie
    test_repo = EPCRepository(db_path=temp_db_path)
    
    # 3. Podmieniamy (override) zależność FastAPI
    app.dependency_overrides[get_repo] = lambda: test_repo
    
    # Zwracamy klienta do testów
    client = TestClient(app)
    yield client
    
    # 4. Sprzątanie po teście (teardown)
    app.dependency_overrides.clear()
    os.remove(temp_db_path)

def test_app_is_running(test_client):
    # Test sprawdzający czy aplikacja w ogóle odpowiada (docs)
    response = test_client.get("/docs")
    assert response.status_code == 200

def test_ue_attach_and_list(test_client):
    # Krok 1: Sprawdzenie, czy z początku nie ma podłączonych terminali (UE)
    resp = test_client.get("/ues")
    assert resp.status_code == 200
    assert resp.json() == {"ues": []}

    # Krok 2: Dołączenie (attach) nowego UE
    ue_data = {"ue_id": 100}
    resp = test_client.post("/ues", json=ue_data)
    assert resp.status_code == 200
    assert resp.json() == {"status": "attached", "ue_id": 100}
    
    # Krok 3: Weryfikacja czy UE zostało dodane do listy
    resp = test_client.get("/ues")
    assert resp.status_code == 200
    assert resp.json() == {"ues": [100]}

def test_ue_fail_duplicate_attach(test_client):
    # Próba podłączenia dwa razy tego samego UE (edge condition)
    test_client.post("/ues", json={"ue_id": 50})
    resp = test_client.post("/ues", json={"ue_id": 50})
    
    # Zwraca kod 400 Bad Request
    assert resp.status_code == 400
    assert "already attached" in resp.json()["detail"].lower()