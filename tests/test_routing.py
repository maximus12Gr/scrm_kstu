import random

from stcs.core.routing import choose_next_road, get_direction, turn_direction


def test_direction_and_turn_mapping():
    assert get_direction("I1", "I2") == "EAST"
    assert get_direction("I2", "I5") == "SOUTH"
    assert turn_direction("EAST", "SOUTH") == "RIGHT"
    assert turn_direction("EAST", "EAST") == "STRAIGHT"


def test_turn_probabilities_select_only_legal_weighted_movement():
    incoming = {
        "from": "I1",
        "to": "I2",
        "turn_probabilities": {"straight": 0, "right": 1, "left": 0},
    }
    outgoing = [
        {"id": "westbound", "from": "I2", "to": "I1"},
        {"id": "eastbound", "from": "I2", "to": "I3"},
        {"id": "southbound", "from": "I2", "to": "I5"},
    ]

    assert choose_next_road(incoming, outgoing, random.Random(5))["id"] == "southbound"
