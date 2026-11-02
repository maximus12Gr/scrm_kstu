"""Compact FR-18 time series derived from the run's persisted model snapshots.

Queue and speed describe cars inside the network. Waiting is the mean ongoing
stop duration of cars waiting on intersection approaches, weighted by queue
length. Throughput counts vehicles leaving the network during each sampling
interval; it is a rate per model hour, not the cumulative number of exits.
"""

from collections.abc import Iterable
import math


def _number(value):
    """Old snapshots can lack fields; missing data must not become a zero."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if math.isfinite(value) and value >= 0:
            return value
    return None


def _mean_wait(state: dict) -> float | None:
    intersections = state.get("intersections")
    if not isinstance(intersections, dict) or not intersections:
        return None
    count = 0
    weighted_wait = 0.0
    for directions in intersections.values():
        if not isinstance(directions, dict) or not directions:
            return None
        for approach in directions.values():
            if not isinstance(approach, dict):
                return None
            queue = _number(approach.get("queue"))
            if queue is None:
                return None
            if queue:
                wait = _number(approach.get("avg_wait_s"))
                if wait is None:
                    return None
                weighted_wait += queue * wait
                count += queue
    return round(weighted_wait / count, 3) if count else 0.0


def metric_points(snapshots: Iterable[tuple[float, dict]]) -> list[dict]:
    """Read snapshots ordered by (model time, id), retaining the last duplicate.

    Only the current and previous snapshots are needed, so the database query
    can be streamed without keeping all vehicle positions in memory.
    """
    points = []
    previous_time = None
    previous_completed = None

    def append_point(time_s, state):
        nonlocal previous_time, previous_completed
        stats = state.get("stats") or {}
        completed = _number(stats.get("completed_trips"))
        throughput = None
        if (previous_time is not None and time_s > previous_time
                and completed is not None and previous_completed is not None
                and completed >= previous_completed):
            throughput = round((completed - previous_completed) * 3600 / (time_s - previous_time), 3)
        points.append({
            "time_s": time_s,
            "queue_vehicles": _number(stats.get("stopped")),
            "avg_wait_s": _mean_wait(state),
            "avg_speed_kmh": _number(stats.get("avg_speed_kmh")),
            "throughput_veh_h": throughput,
        })
        previous_time, previous_completed = time_s, completed

    pending = None
    for time_s, state in snapshots:
        if pending is not None and time_s != pending[0]:
            append_point(*pending)
        pending = (time_s, state)
    if pending is not None:
        append_point(*pending)
    return points
