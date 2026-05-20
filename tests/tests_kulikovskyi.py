import pytest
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
