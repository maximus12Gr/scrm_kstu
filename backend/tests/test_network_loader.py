import json

import pytest

from app.config import settings
from app.network_loader import NetworkFileError, validate_network


@pytest.mark.parametrize("case", ["capacity", "rate", "turn", "signal", "green_bounds", "event", "pedestrian_speed", "pedestrian_rate", "pedestrian_crosswalk"])
def test_rejects_unsafe_model_configuration(case):
    network = json.loads(settings.network_file.read_text(encoding="utf-8"))
    if case == "capacity":
        network["roads"][0]["capacity_veh"] = 0
    elif case == "rate":
        network["scenarios"]["S1"]["entry_rates_veh_h"]["N1"] = -1
    elif case == "turn":
        network["turn_probabilities"] = {"straight": 1.1, "right": -0.1, "left": 0}
    elif case == "signal":
        network["signal_defaults"]["yellow_s"] = 0
    elif case == "green_bounds":
        network["signal_defaults"]["min_green_s"] = 61
        network["signal_defaults"]["max_green_s"] = 60
    elif case == "event":
        network["scenarios"]["S3"]["events"][0]["duration_s"] = -10
    elif case == "pedestrian_speed":
        network["pedestrian_defaults"]["walking_speed_m_s"] = 0
    elif case == "pedestrian_rate":
        network["pedestrian_defaults"]["arrival_rate_ped_h"] = -1
    else:
        network["pedestrian_defaults"]["arrival_rates_ped_h"] = {"I99-N": 100}
    with pytest.raises(NetworkFileError):
        validate_network(network)
