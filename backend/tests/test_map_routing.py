import json

from app.config import settings
from app.routing import calculate_routes


def test_routes_avoid_closures_and_are_ordered_by_estimated_time():
    network = json.loads(settings.network_file.read_text(encoding="utf-8"))
    result = calculate_routes(network, {"roads": {"I1-I2": {"status": "closed"}}}, "I1", "I3")
    assert len(result) == 3
    assert all(route["nodes"][0] == "I1" and route["nodes"][-1] == "I3" for route in result)
    assert all("I1-I2" not in route["roads"] for route in result)
    assert [route["estimated_s"] for route in result] == sorted(route["estimated_s"] for route in result)
    assert all(len(set(route["nodes"])) == len(route["nodes"]) for route in result)


def test_route_endpoint_validates_input_and_requires_login(client):
    response = client.post('/api/routes', json={'origin': 'I1', 'destination': 'I3'})
    assert response.status_code == 200
    assert len(response.json()['routes']) == 3
    assert client.post('/api/routes', json={'origin': 'I1', 'destination': 'I1'}).status_code == 422
    try:
        client.post('/api/auth/logout')
        assert client.post('/api/routes', json={'origin': 'I1', 'destination': 'I3'}).status_code == 401
    finally:
        client.post('/api/auth/login', json={'username': 'admin', 'password': 'admin123'})
