import pytest
from epc.models import StartTrafficRequest

# test models

def test_start_traffic_request_target_bps_rounding():
    mbps_value = 0.0000001
    request = StartTrafficRequest(protocol="tcp", Mbps=mbps_value)
    
    result_bps = request.target_bps()
    
    assert result_bps == 0
