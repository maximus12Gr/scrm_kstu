"""Compact FR-18 time series derived from the run's persisted model snapshots.

Queue and speed describe cars inside the network. Waiting follows the
specification (7.1): how long, on average, a car has stood still since the run
started, over every car that entered the network (finished or still driving). Snapshots saved before this statistic existed
fall back to the mean ongoing stop duration of cars queued on approaches.
Throughput counts vehicles leaving the network during each sampling interval;
it is a rate per model hour, not the cumulative number of exits.
"""

from collections.abc import Iterable
import math


METRIC_KEYS = ("queue_vehicles", "avg_wait_s", "avg_speed_kmh", "throughput_veh_h")
COMPARISON_MODES = ("fixed", "adaptive", "coordinated")


class ComparisonError(ValueError):
    """Saved runs do not provide a defensible, common comparison interval."""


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


def _trip_wait(state: dict) -> float | None:
    stats = state.get("stats") or {}
    if "avg_vehicle_wait_s" in stats:
        value = stats["avg_vehicle_wait_s"]
        return _number(value) if value is not None else None
    return _mean_wait(state)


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
            "avg_wait_s": _trip_wait(state),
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


def integrate(points: list[dict], horizon: float, cumulative: tuple[str, ...] = ()) -> dict:
    """Time-weighted means of one series over [0, horizon].

    Queue, wait and speed use the trapezoidal rule; throughput uses the rate
    recorded for each interval. A metric with any unmeasured interval is None.
    Keys in ``cumulative`` are already averages since the start of the run
    (stopped time per car), so their value at the horizon is the result.
    """
    weighted = dict.fromkeys(METRIC_KEYS, 0.0)
    coverage = dict.fromkeys(METRIC_KEYS, 0.0)
    for previous, point in zip(points, points[1:]):
        if point["time_s"] > horizon:
            break
        duration = point["time_s"] - previous["time_s"]
        if duration <= 0:
            continue
        for key in METRIC_KEYS:
            if key == "throughput_veh_h":
                value = _number(point.get(key))
            else:
                a, b = _number(previous.get(key)), _number(point.get(key))
                value = (a + b) / 2 if a is not None and b is not None else None
            if value is not None:
                weighted[key] += value * duration
                coverage[key] += duration
    metrics = {
        key: round(weighted[key] / horizon, 6)
        if math.isclose(coverage[key], horizon, abs_tol=1e-6) else None
        for key in METRIC_KEYS
    }
    for key in cumulative:
        at_horizon = [point for point in points if point["time_s"] <= horizon]
        value = _number(at_horizon[-1].get(key)) if at_horizon else None
        metrics[key] = round(value, 6) if value is not None else None
        coverage[key] = horizon if value is not None else 0.0
    throughput = metrics["throughput_veh_h"]
    return {
        "metrics": metrics,
        "completed_trips": round(weighted["throughput_veh_h"] / 3600)
        if throughput is not None else None,
        "coverage_s": {key: round(value, 6) for key, value in coverage.items()},
    }


CUMULATIVE_WAIT = ("avg_wait_s",)


def compare_series(series: list[list[dict]], cumulative: tuple[str, ...] = ()) -> tuple[float, list[dict]]:
    """Compare three persisted series on a *shared measured* interval.

    An exit count is only known at snapshot boundaries. Interpolating it across
    an unmeasured partial interval invents trips, while silently dropping that
    interval gives modes different denominators. Use the last timestamp present
    in every series, then integrate queue/wait/speed by the trapezoidal rule and
    interval throughput by its recorded rate. Missing observations invalidate
    the entire affected average instead of biasing it toward known intervals.
    """
    if len(series) != len(COMPARISON_MODES):
        raise ComparisonError("Для сравнения нужны измерения трёх режимов.")
    if any(not points or points[0]["time_s"] != 0 for points in series):
        raise ComparisonError("Для сравнения нужны сохранённые измерения с начала каждого запуска (0 с).")
    common = set.intersection(*(set(point["time_s"] for point in points) for points in series))
    horizon = max(common, default=0)
    if horizon <= 0:
        raise ComparisonError("Нет общего интервала измерений. Дождитесь сохранения следующего снимка каждого режима.")
    rows = [integrate(points, horizon, cumulative) for points in series]
    return horizon, rows
