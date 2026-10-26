"""Compatibility import for callers of the original prototype engine."""

from app.simulation.traffic_engine import (
    ACCEL, COMFORT_DECEL, GAP_M, LEFT, RIGHT, TrafficEngine, _Road, _Vehicle, _heading,
)

StubEngine = TrafficEngine
