import json
from pathlib import Path

from stcs.core.signals import get_signal


ROOT = Path(__file__).resolve().parents[1]


def test_fixed_plan_matches_90_second_requirement():
    config = json.loads((ROOT / "config" / "algorithms.json").read_text(encoding="utf-8"))
    assert config["fixed_signal_plan"] == {
        "green_seconds": 41,
        "yellow_seconds": 3,
        "all_red_seconds": 1,
    }


def test_signal_phase_boundaries_and_cycle_repeat():
    assert get_signal("I1", 0) == "NS_GREEN"
    assert get_signal("I1", 40) == "NS_GREEN"
    assert get_signal("I1", 41) == "NS_YELLOW"
    assert get_signal("I1", 44) == "ALL_RED"
    assert get_signal("I1", 45) == "EW_GREEN"
    assert get_signal("I1", 86) == "EW_YELLOW"
    assert get_signal("I1", 89) == "ALL_RED"
    assert get_signal("I1", 90) == "NS_GREEN"


def test_invalid_signal_durations_are_rejected():
    try:
        get_signal("I1", 0, green_seconds=0)
    except ValueError:
        pass
    else:
        raise AssertionError("zero-length green phase was accepted")
