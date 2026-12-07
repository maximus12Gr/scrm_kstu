"""Серии прогонов (этап 60 %, ТЗ п. 7.2).

Одно и то же сочетание «ситуация + режим» прогоняется несколько раз с разным
входным потоком (seed). Для всех режимов используются одинаковые наборы потоков,
поэтому сравнение честное. Каждый прогон сохраняется отдельной записью
SimulationRun со снимками каждые 10 модельных секунд, так что прогоны не
перезаписывают друг друга и доступны для графиков и сравнения режимов.

Серия считается в фоновом потоке без привязки к реальному времени и не
затрагивает текущее моделирование на карте.
"""

import copy
import logging
import math
import statistics
import threading

from sqlalchemy import select

from app.analytics import CUMULATIVE_WAIT, integrate, metric_points
from app.config import settings
from app.db import SessionLocal
from app.models import ExperimentSeries, RunState, RunStatus, SeriesStatus, SimulationRun, utcnow
from app.simulation import create_engine
from app.simulation.manager import ALLOWED_MODES, SimulationManager

log = logging.getLogger(__name__)

MAX_RUNS_PER_MODE = 10
MIN_DURATION_S = 60
# Снимки пишутся в БД пачками, чтобы не делать коммит на каждый снимок.
SNAPSHOT_BATCH = 30

# Показатели прогона: средние по времени из снимков и итоги из summary движка.
RESULT_KEYS = (
    "queue_vehicles", "avg_wait_s", "avg_speed_kmh", "throughput_veh_h",
    "completed_trips", "avg_travel_time_s", "avg_stops_per_vehicle",
)


class ExperimentError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


class ExperimentRunner:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    @property
    def busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, network_id: int, network: dict, scenario: str, modes: list[str],
              seed_start: int, runs: int, duration_s: int, user: str | None) -> int:
        if scenario not in network["scenarios"]:
            raise ExperimentError(f"Неизвестная ситуация '{scenario}'")
        modes = [mode for mode in ALLOWED_MODES if mode in set(modes)]
        if not modes:
            raise ExperimentError("Выберите хотя бы один режим светофоров.")
        if not 1 <= runs <= MAX_RUNS_PER_MODE:
            raise ExperimentError(f"Число прогонов на режим: от 1 до {MAX_RUNS_PER_MODE}.")
        scenario_duration = _scenario_duration(network["scenarios"][scenario])
        if not MIN_DURATION_S <= duration_s <= scenario_duration:
            raise ExperimentError(
                f"Длительность прогона: от {MIN_DURATION_S} до {int(scenario_duration)} модельных секунд.")
        seeds = [seed_start + i for i in range(runs)]

        with self._lock:
            if self.busy:
                raise ExperimentError("Уже выполняется другая серия. Дождитесь её завершения.", 409)
            with SessionLocal() as db:
                series = ExperimentSeries(
                    network_id=network_id, scenario=scenario, modes=modes, seeds=seeds,
                    duration_s=duration_s, status=SeriesStatus.running, run_ids=[], created_by=user,
                )
                db.add(series)
                db.commit()
                series_id = series.id
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._run_series, name=f"experiment-series-{series_id}", daemon=True,
                args=(series_id, network_id, copy.deepcopy(network), scenario, modes, seeds, duration_s, user),
            )
            self._thread.start()
        log.info("Серия %s: %s, режимы %s, seed %s, %s с", series_id, scenario, modes, seeds, duration_s)
        return series_id

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)

    # ---------- фоновый поток ----------
    def _run_series(self, series_id, network_id, network, scenario, modes, seeds, duration_s, user):
        try:
            # Сначала все режимы для одного потока: пары для сравнения готовы раньше.
            for seed in seeds:
                for mode in modes:
                    if self._stop.is_set():
                        raise _Stopped()
                    run_id = self._run_one(series_id, network_id, network, scenario, mode, seed, duration_s, user)
                    with SessionLocal() as db:
                        series = db.get(ExperimentSeries, series_id)
                        series.run_ids = [*series.run_ids, run_id]
                        db.commit()
            _finish_series(series_id, SeriesStatus.completed)
            log.info("Серия %s завершена", series_id)
        except _Stopped:
            _finish_series(series_id, SeriesStatus.failed, "Сервер остановлен во время серии.")
        except Exception as error:  # noqa: BLE001 — ошибка должна попасть в серию, а не потеряться в потоке
            log.exception("Ошибка в серии %s", series_id)
            _finish_series(series_id, SeriesStatus.failed, f"Ошибка при расчёте: {error}"[:500])

    def _run_one(self, series_id, network_id, network, scenario, mode, seed, duration_s, user) -> int:
        engine = create_engine(network, scenario, seed, mode)
        experiment = SimulationManager._experiment_parameters(network, scenario, seed)
        with SessionLocal() as db:
            run = SimulationRun(
                network_id=network_id, scenario=scenario, mode=mode, seed=seed, speed=1,
                duration_s=duration_s, status=RunStatus.running, started_by=user,
            )
            db.add(run)
            db.commit()
            run_id = run.id

        interval = settings.snapshot_interval
        snapshots: list[tuple[float, dict]] = []
        pending: list[tuple[float, dict]] = []

        def snapshot():
            state = engine.get_state()
            state["_experiment"] = dict(experiment)
            state["_series"] = series_id
            item = (engine.time, state)
            snapshots.append((engine.time, {"stats": state.get("stats"),
                                            "intersections": state.get("intersections")}))
            pending.append(item)
            if len(pending) >= SNAPSHOT_BATCH:
                _save_states(run_id, pending)
                pending.clear()

        try:
            snapshot()
            next_t = interval
            while engine.time < duration_s - 1e-9 and not engine.finished:
                if self._stop.is_set():
                    raise _Stopped()
                engine.step(settings.sim_dt)
                if engine.time >= next_t - 1e-9:
                    snapshot()
                    next_t = (math.floor((engine.time + 1e-9) / interval) + 1) * interval
            if snapshots[-1][0] != engine.time:
                snapshot()
            _save_states(run_id, pending)
        except BaseException:
            _save_states(run_id, pending)
            _finish_run(run_id, engine, RunStatus.stopped, series_id, None)
            raise

        points = metric_points(snapshots)
        # Ожидание на автомобиль (ТЗ 7.1) накопительное: берётся значение на конце прогона,
        # как и в сравнении режимов.
        cumulative = CUMULATIVE_WAIT if all("avg_vehicle_wait_s" in (state.get("stats") or {})
                                            for _, state in snapshots) else ()
        averages = integrate(points, points[-1]["time_s"], cumulative) if len(points) > 1 else None
        _finish_run(run_id, engine, RunStatus.completed, series_id, averages)
        return run_id


class _Stopped(Exception):
    pass


def _scenario_duration(scenario: dict) -> float:
    return float(scenario.get("duration_s", scenario.get("duration_minutes", 60) * 60))


def _save_states(run_id: int, items: list[tuple[float, dict]]) -> None:
    if not items:
        return
    with SessionLocal() as db:
        db.add_all(RunState(run_id=run_id, model_time_s=t, state=state) for t, state in items)
        run = db.get(SimulationRun, run_id)
        run.model_time_s = items[-1][0]
        db.commit()


def _finish_run(run_id, engine, status, series_id, averages) -> None:
    with SessionLocal() as db:
        run = db.get(SimulationRun, run_id)
        run.status = status
        run.model_time_s = engine.time
        run.finished_at = utcnow()
        run.summary = {**engine.summary(), "series_id": series_id,
                       "averages": averages["metrics"] if averages else None}
        db.commit()


def _finish_series(series_id: int, status: SeriesStatus, error: str | None = None) -> None:
    with SessionLocal() as db:
        series = db.get(ExperimentSeries, series_id)
        series.status = status
        series.error = error
        series.finished_at = utcnow()
        db.commit()


def recover_series() -> None:
    """Серии, прерванные остановкой сервера, помечаются как незавершённые."""
    with SessionLocal() as db:
        for series in db.scalars(select(ExperimentSeries).where(ExperimentSeries.status == SeriesStatus.running)):
            series.status = SeriesStatus.failed
            series.error = "Сервер был остановлен во время серии."
            series.finished_at = utcnow()
        db.commit()


# ---------- результаты ----------
def run_result(run: SimulationRun) -> dict:
    summary = run.summary or {}
    averages = summary.get("averages") or {}
    values = {
        "queue_vehicles": averages.get("queue_vehicles"),
        "avg_wait_s": averages.get("avg_wait_s"),
        "avg_speed_kmh": averages.get("avg_speed_kmh"),
        "throughput_veh_h": summary.get("throughput_veh_h"),
        "completed_trips": summary.get("completed_trips"),
        "avg_travel_time_s": summary.get("avg_travel_time_s"),
        "avg_stops_per_vehicle": summary.get("avg_stops_per_vehicle"),
    }
    return {"run_id": run.id, "mode": run.mode, "seed": run.seed, "status": run.status.value,
            "model_time_s": run.model_time_s, "metrics": values}


def aggregate(rows: list[dict], modes: list[str]) -> list[dict]:
    """Среднее, разброс (стандартное отклонение), минимум и максимум по каждому режиму."""
    result = []
    for mode in modes:
        mode_rows = [row for row in rows if row["mode"] == mode and row["status"] == "completed"]
        metrics = {}
        for key in RESULT_KEYS:
            values = [row["metrics"][key] for row in mode_rows
                      if isinstance(row["metrics"].get(key), (int, float))]
            metrics[key] = None if not values else {
                "mean": round(statistics.fmean(values), 3),
                "std": round(statistics.stdev(values), 3) if len(values) > 1 else 0.0,
                "min": round(min(values), 3),
                "max": round(max(values), 3),
                "n": len(values),
            }
        result.append({"mode": mode, "runs": len(mode_rows), "metrics": metrics})
    return result


def series_payload(db, series: ExperimentSeries) -> dict:
    runs = db.scalars(select(SimulationRun).where(SimulationRun.id.in_(series.run_ids or []))).all()
    by_id = {run.id: run for run in runs}
    rows = [run_result(by_id[run_id]) for run_id in series.run_ids or [] if run_id in by_id]
    return {
        "id": series.id, "network_id": series.network_id, "scenario": series.scenario,
        "modes": series.modes, "seeds": series.seeds, "duration_s": series.duration_s,
        "status": series.status.value, "error": series.error, "created_by": series.created_by,
        "created_at": series.created_at, "finished_at": series.finished_at,
        "total_runs": len(series.modes) * len(series.seeds), "done_runs": len(rows),
        "runs": rows, "aggregates": aggregate(rows, series.modes),
    }


runner = ExperimentRunner()
