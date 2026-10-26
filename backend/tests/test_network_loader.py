import json

import pytest

from app.config import settings
from app.network_loader import NetworkFileError, validate_network


@pytest.mark.parametrize("case", ["capacity", "rate", "turn", "signal", "event"])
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
    else:
        network["scenarios"]["S3"]["events"][0]["duration_s"] = -10
    with pytest.raises(NetworkFileError):
        validate_network(network)
