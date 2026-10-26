from pathlib import Path

from stcs.core.network import load_network


ROOT = Path(__file__).resolve().parents[1]


def test_configured_network_is_complete_and_valid():
    network = load_network(ROOT / "config" / "network.json")

    assert len(network["intersections"]) == 9
    assert len(network["boundary_points"]) == 12
    assert sum(road["type"] == "internal" for road in network["roads"]) == 24
    assert sum(road["type"] == "boundary" for road in network["roads"]) == 24


def test_network_loader_rejects_unknown_road_endpoint(tmp_path):
    import json

    source = load_network(ROOT / "config" / "network.json")
    source["roads"][0]["to"] = "UNKNOWN"
    path = tmp_path / "network.json"
    path.write_text(json.dumps(source), encoding="utf-8")

    try:
        load_network(path)
    except ValueError as error:
        assert "unknown point" in str(error)
    else:
        raise AssertionError("invalid network endpoint was accepted")
