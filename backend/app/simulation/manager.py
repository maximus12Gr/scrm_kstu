"""Управление моделированием: запуск, пауза, сброс, ускорение,
рассылка состояния в интерфейс и сохранение в базу данных."""

import asyncio
import contextlib
import hashlib
import json
import logging
import math
import time
from dataclasses import dataclass

from sqlalchemy import select

from app.config import settings
from app.db import SessionLocal
from app import journal
from app.models import RunState, RunStatus, SimulationRun, TrafficEvent, utcnow
from app.simulation import create_engine
from app.simulation.engine import SimulationEngine
from app.simulation.traffic_engine import TrafficEngine
from app.simulation.green_wave import resolve_green_wave

log = logging.getLogger(__name__)

ALLOWED_SPEEDS = (1, 5, 10)
ALLOWED_MODES = ("fixed", "adaptive", "coordinated")
# Сколько модельных секунд максимум догоняем за один такт (защита от «зависания»)
MAX_CATCHUP_S = 5.0


class SimulationError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


@dataclass
class RunInfo:
    id: int
    scenario: str
    mode: str
    seed: int
    duration_s: float
    network_id: int | None = None
    green_wave: dict | None = None


class SimulationManager:
    def __init__(self) -> None:
        self.engine: SimulationEngine | None = None
        self.run: RunInfo | None = None
        self.prepared: dict | None = None
        self.status: str = "idle"  # idle | prepared | running | paused | completed
        self.speed: int = 1
        self._task: asyncio.Task | None = None
        self._subscribers: set[asyncio.Queue] = set()
        self._lock = asyncio.Lock()
        self._last_snapshot_t = -1e9
        self._next_snapshot_t = 0.0
        self._last_signal_phase: tuple[tuple[str, str, str], ...] = ()
        self._experiment: dict | None = None
        self._last_snapshot_experiment: dict | None = None

    async def startup(self) -> None:
        """Reset transient state and close runs interrupted by a previous process."""
        self.engine = None
        self.run = None
        self.prepared = None
        self.status = "idle"
        self.speed = 1
        self._task = None
        self._subscribers.clear()
        self._lock = asyncio.Lock()
        self._last_snapshot_t = -1e9
        self._next_snapshot_t = 0.0
        self._experiment = None
        self._last_snapshot_experiment = None
        await asyncio.to_thread(self._db_recover_runs)

    # ---------- публичные команды ----------
    @staticmethod
    def _experiment_parameters(network: dict, scenario: str, seed: int) -> dict:
        # Mode is the experimental variable; viewing speed cannot change results.
        # Normalise 15 and 15.0 so saving unchanged settings keeps the same key.
        def normalise(value):
            if isinstance(value, dict):
                return {key: normalise(item) for key, item in value.items()}
            if isinstance(value, list):
                return [normalise(item) for item in value]
            if isinstance(value, float) and value.is_integer():
                return int(value)
            return value

        parameters = normalise({"network": network, "scenario": scenario, "seed": seed,
                                "sim_dt": settings.sim_dt, "model": "traffic-100-v3"})
        signature = hashlib.sha256(json.dumps(parameters, sort_keys=True, ensure_ascii=False,
                                             separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()
        return {"version": 1, "signature": signature, "changed": False,
                "signal_defaults": dict(network["signal_defaults"]), "sim_dt": settings.sim_dt}

    def _state(self) -> dict | None:
        if self.engine is None:
            return None
        state = self.engine.get_state()
        if self._experiment is not None:
            state["_experiment"] = dict(self._experiment)
        return state

    @staticmethod
    def _validate_request(network: dict, scenario: str, mode: str, speed: int,
                          green_wave_corridor: list[str] | None = None) -> dict | None:
        if mode not in ALLOWED_MODES:
            raise SimulationError(f"Неизвестный режим '{mode}'")
        if speed not in ALLOWED_SPEEDS:
            raise SimulationError(f"Допустимое ускорение: {ALLOWED_SPEEDS}")
        if scenario not in network["scenarios"]:
            raise SimulationError(f"Неизвестный сценарий '{scenario}'")
        if green_wave_corridor is not None and mode != "coordinated":
            raise SimulationError("Выбор главной улицы доступен в режиме «Зелёная волна».")
        try:
            return resolve_green_wave(network, green_wave_corridor) if mode == "coordinated" else None
        except ValueError as error:
            raise SimulationError(str(error)) from error

    @staticmethod
    def _preparation(network_id, scenario, seed, mode, wave):
        return {"network_id": network_id, "scenario": scenario, "seed": seed, "mode": mode,
                **({"green_wave": wave} if wave else {})}

    async def prepare(self, network_id: int, network: dict, scenario: str, seed: int,
                      mode: str = "fixed", speed: int = 1,
                      green_wave_corridor: list[str] | None = None) -> dict:
        async with self._lock:
            if self.status in ("running", "paused"):
                raise SimulationError("Сначала сбросьте текущий запуск.", 409)
            wave = self._validate_request(network, scenario, mode, speed, green_wave_corridor)
            engine = create_engine(network, scenario, seed, mode, green_wave_corridor)
            await self._stop_task()
            self.engine = engine
            self._experiment = self._experiment_parameters(network, scenario, seed)
            self.run = None
            self.prepared = self._preparation(network_id, scenario, seed, mode, wave)
            self.speed = speed
            self.status = "prepared"
        await self._broadcast()
        return self.status_dict()

    async def start(self, network_id: int, network: dict, scenario: str, seed: int,
                    mode: str = "fixed", speed: int = 1, user: str | None = None,
                    green_wave_corridor: list[str] | None = None) -> dict:
        async with self._lock:
            if self.status in ("running", "paused"):
                raise SimulationError("Моделирование уже запущено. Сначала сбросьте его.", 409)
            wave = self._validate_request(network, scenario, mode, speed, green_wave_corridor)
            if self.status == "prepared":
                loaded_wave = (self.prepared or {}).get("green_wave")
                if wave and loaded_wave and wave["intersections"] == loaded_wave["intersections"]:
                    wave = loaded_wave  # Continue the exact loaded offsets, including legacy defaults.
                if self.prepared != self._preparation(network_id, scenario, seed, mode, wave):
                    raise SimulationError("Параметры изменены. Загрузите ситуацию заново перед пуском.", 409)
                if self._experiment != self._experiment_parameters(network, scenario, seed):
                    raise SimulationError("Настройки сети изменены. Загрузите ситуацию заново перед пуском.", 409)
                engine = self.engine
            else:
                engine = create_engine(network, scenario, seed, mode, green_wave_corridor)
                self._experiment = self._experiment_parameters(network, scenario, seed)
            scenario_config = network["scenarios"][scenario]
            duration = float(scenario_config.get(
                "duration_s", scenario_config.get("duration_minutes", 60) * 60
            ))
            run_id = await asyncio.to_thread(
                self._db_create_run, network_id, scenario, mode, seed, speed, duration, user, wave
            )
            self.engine = engine
            self.prepared = None
            self.run = RunInfo(run_id, scenario, mode, seed, duration, network_id=network_id, green_wave=wave)
            self.speed = speed
            self.status = "running"
            self._last_signal_phase = engine.signal_signature()
            self._last_snapshot_t = -1e9
            self._next_snapshot_t = 0.0
            self._last_snapshot_experiment = None
            await self._save_snapshot()
            engine.controls.observe()
            await self._save_control_events()
            self._task = asyncio.create_task(self._loop(), name=f"simulation-run-{run_id}")
            log.info("Запуск %s: сценарий %s, seed %s, ускорение x%s", run_id, scenario, seed, speed)
        await self._broadcast()
        return self.status_dict()

    async def pause(self) -> dict:
        async with self._lock:
            if self.status != "running":
                raise SimulationError("Моделирование не выполняется", 409)
            self.status = "paused"
            await self._save_snapshot(force=True)
            await asyncio.to_thread(self._db_update_run, RunStatus.paused)
        await self._broadcast()
        return self.status_dict()

    async def resume(self) -> dict:
        async with self._lock:
            if self.status != "paused":
                raise SimulationError("Моделирование не на паузе", 409)
            self.status = "running"
            await asyncio.to_thread(self._db_update_run, RunStatus.running)
        await self._broadcast()
        return self.status_dict()

    async def set_speed(self, speed: int) -> dict:
        if speed not in ALLOWED_SPEEDS:
            raise SimulationError(f"Допустимое ускорение: {ALLOWED_SPEEDS}")
        async with self._lock:
            self.speed = speed
            if self.run:
                await asyncio.to_thread(self._db_update_run, None)
        await self._broadcast()
        return self.status_dict()

    async def set_green_bounds(self, minimum: float, maximum: float) -> None:
        async with self._lock:
            if isinstance(self.engine, TrafficEngine):
                changed = (self.engine.min_green_s, self.engine.max_green_s) != (minimum, maximum)
                self.engine.set_green_bounds(minimum, maximum)
                if changed and self.status in ("prepared", "running", "paused") and self._experiment:
                    # Keep the flag even if settings are later restored. Such a run
                    # no longer represents one unchanged experimental condition.
                    self._experiment = {**self._experiment, "changed": True}
                    await self._save_snapshot(force=True)
                await self._broadcast()

    async def reset(self) -> dict:
        """Останавливает текущий запуск (результаты сохраняются) и возвращает систему в исходное состояние."""
        async with self._lock:
            await self._stop_task()
            if self.run and self.status in ("running", "paused"):
                had_corridor = False
                if isinstance(self.engine, TrafficEngine):
                    corridor = self.engine.controls.corridor
                    had_corridor = bool(corridor and corridor["status"] == "active")
                    self.engine.controls.end_corridor("cancelled", "Проезд прерван при остановке моделирования.")
                await self._save_control_events()
                await self._save_snapshot(force=True, record_repeat=had_corridor)
                await asyncio.to_thread(self._db_finish_run, RunStatus.stopped)
            self.engine = None
            self.run = None
            self.prepared = None
            self._experiment = None
            self.status = "idle"
        await self._broadcast()
        return self.status_dict()

    async def traffic_command(self, run_id: int, operation, *args):
        async with self._lock:
            if (self.status not in ("running", "paused") or not self.run or self.run.id != run_id
                    or not isinstance(self.engine, TrafficEngine)):
                raise SimulationError("Запуск изменился. Обновите карту и выберите действующий запуск.", 409)
            controls = self.engine.controls
            try:
                count = len(controls.events)
                result = getattr(controls, operation)(*args)
            except ValueError as error:
                raise SimulationError(str(error), 409) from error
            if len(controls.events) != count:
                self._experiment = {**self._experiment, "changed": True}
                await self._save_snapshot(force=True, record_repeat=True)
                await self._save_control_events()
            payload = dict(result) if result else None
            await self._broadcast()
        return payload

    async def _save_control_events(self):
        if not self.run or not isinstance(self.engine, TrafficEngine):
            return
        pending = self.engine.controls.events
        journal_items = []
        if pending:
            batch = list(pending)
            await asyncio.to_thread(self._db_add_events, self.run.id, batch)
            del pending[:len(batch)]
            # Этапы приоритетного проезда — решения алгоритма; действия людей журнал пишет из API.
            journal_items += [
                {"category": journal.ALGORITHM, "action": event["kind"], "text": event["text"],
                 "run_id": self.run.id, "model_time_s": event.get("time_s"),
                 "details": {"intersection": event.get("intersectionId"), **(event.get("details") or {})}}
                for event in batch if journal.is_algorithm_event(event)
            ]
        decisions = self.engine.decisions
        if decisions:
            batch = list(decisions)
            del decisions[:len(batch)]
            journal_items += [{"category": journal.ALGORITHM, "run_id": self.run.id, **item} for item in batch]
        if journal_items:
            await asyncio.to_thread(journal.record_many, journal_items)

    @staticmethod
    def _db_add_events(run_id, items):
        with SessionLocal() as db:
            db.add_all(TrafficEvent(run_id=run_id, data=item) for item in items)
            db.commit()

    async def shutdown(self) -> None:
        if self.status in ("running", "paused"):
            await self.reset()
        await self._stop_task()

    # ---------- состояние ----------
    def status_dict(self) -> dict:
        return {
            "status": self.status,
            "speed": self.speed,
            "prepared": self.prepared,
            "allowed_speeds": list(ALLOWED_SPEEDS),
            "run": None if not self.run else {
                "id": self.run.id, "scenario": self.run.scenario, "mode": self.run.mode,
                "network_id": self.run.network_id,
                "green_wave": self.run.green_wave,
                "seed": self.run.seed, "duration_s": self.run.duration_s,
                "model_time_s": round(self.engine.time, 2) if self.engine else None,
            },
        }

    def message(self) -> dict:
        return {"type": "state", **self.status_dict(), "state": self._state()}

    # ---------- подписчики (WebSocket) ----------
    def subscribe(self) -> asyncio.Queue:
        # Keep short signal transitions if several frames arrive within one batch.
        # The bound still prevents a slow connection from accumulating history.
        q: asyncio.Queue = asyncio.Queue(maxsize=16)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subscribers.discard(q)

    async def _broadcast(self) -> None:
        if not self._subscribers:
            return
        msg = self.message()
        for q in list(self._subscribers):
            if q.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    q.get_nowait()
            q.put_nowait(msg)

    # ---------- основной цикл ----------
    async def _loop(self) -> None:
        dt = settings.sim_dt
        tick = min(0.025, settings.broadcast_interval / 2)
        last = time.monotonic()
        last_broadcast = 0.0
        backlog = 0.0
        try:
            while True:
                await asyncio.sleep(tick)
                now = time.monotonic()
                elapsed, last = now - last, now
                # Serialize stepping and persistence with control commands: a pause
                # response guarantees that no pending batch can advance the model.
                async with self._lock:
                    if self.status != "running" or self.engine is None:
                        backlog = 0.0
                        continue

                    backlog = min(backlog + elapsed * self.speed, MAX_CATCHUP_S)
                    while backlog >= dt and not self.engine.finished:
                        self.engine.step(dt)
                        backlog -= dt
                        phase = self.engine.signal_signature()
                        if phase != self._last_signal_phase:
                            self._last_signal_phase = phase
                            # At x10 the one-second all-red phase lasts only
                            # 100 ms. Publish phase boundaries as well as frames.
                            await self._broadcast()
                            await asyncio.sleep(0)
                        if self.engine.time >= self._next_snapshot_t - 1e-9:
                            await self._save_snapshot()

                    if isinstance(self.engine, TrafficEngine):
                        self.engine.controls.observe()
                        if self.engine.finished:
                            self.engine.controls.end_corridor("cancelled", "Модельное время завершилось до прибытия.")
                    await self._save_control_events()

                    if self.engine.finished:
                        await self._save_snapshot(force=True)
                        await asyncio.to_thread(self._db_finish_run, RunStatus.completed)
                        self.status = "completed"
                        await self._broadcast()
                        log.info("Запуск %s завершён", self.run.id if self.run else "?")
                        return

                    if now - last_broadcast >= settings.broadcast_interval:
                        last_broadcast = now
                        await self._broadcast()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Ошибка в цикле моделирования")
            self.status = "paused"
            await self._broadcast()

    async def _stop_task(self) -> None:
        if self._task and not self._task.done() and self._task is not asyncio.current_task():
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        self._task = None

    async def _save_snapshot(self, force: bool = False, record_repeat: bool = False) -> None:
        if not (self.engine and self.run):
            return
        t = self.engine.time
        if not force and t < self._next_snapshot_t - 1e-9:
            return
        if record_repeat or t != self._last_snapshot_t or self._experiment != self._last_snapshot_experiment:
            await asyncio.to_thread(self._db_save_state, self.run.id, t, self._state())
            self._last_snapshot_t = t
            self._last_snapshot_experiment = dict(self._experiment) if self._experiment else None
        if not force:
            # Pause/settings/final snapshots are extra observations, not a new
            # sampling origin. All modes keep common model-time checkpoints.
            interval = settings.snapshot_interval
            self._next_snapshot_t = (math.floor((t + 1e-9) / interval) + 1) * interval

    # ---------- работа с БД (выполняется в отдельном потоке) ----------
    @staticmethod
    def _db_recover_runs() -> None:
        with SessionLocal() as db:
            interrupted = db.scalars(
                select(SimulationRun).where(SimulationRun.status.in_([RunStatus.running, RunStatus.paused]))
            ).all()
            for run in interrupted:
                saved = db.scalar(
                    select(RunState).where(RunState.run_id == run.id)
                    .order_by(RunState.model_time_s.desc(), RunState.id.desc()).limit(1)
                )
                run.status = RunStatus.stopped
                run.finished_at = utcnow()
                run.summary = {"model_time_s": run.model_time_s, "interrupted": True}
                if saved:
                    run.model_time_s = saved.model_time_s
                    run.summary.update(saved.state.get("stats", {}))
                    run.summary["model_time_s"] = saved.model_time_s
                    if saved.state.get("green_wave"):
                        run.summary["green_wave"] = saved.state["green_wave"]
                    corridor = saved.state.get("corridor")
                    if corridor and corridor["status"] == "active":
                        db.add(TrafficEvent(run_id=run.id, data={
                            "kind": "corridor_interrupted", "level": "warn",
                            "text": "Приоритетный проезд прерван перезапуском сервера.",
                            "time_s": saved.model_time_s,
                            "intersectionId": corridor.get("intersection", corridor["nodes"][0]),
                            "details": {"corridor_id": corridor["id"], "nodes": corridor["nodes"]},
                        }))
            db.commit()

    @staticmethod
    def _db_create_run(network_id, scenario, mode, seed, speed, duration, user, wave=None) -> int:
        with SessionLocal() as db:
            run = SimulationRun(
                network_id=network_id, scenario=scenario, mode=mode, seed=seed, speed=speed,
                duration_s=duration, status=RunStatus.running, started_by=user,
                summary={"green_wave": wave} if wave else None,
            )
            db.add(run)
            db.commit()
            return run.id

    def _db_update_run(self, status: RunStatus | None) -> None:
        if not self.run:
            return
        with SessionLocal() as db:
            run = db.get(SimulationRun, self.run.id)
            if status is not None:
                run.status = status
            run.speed = self.speed
            if self.engine:
                run.model_time_s = self.engine.time
            db.commit()

    def _db_finish_run(self, status: RunStatus) -> None:
        with SessionLocal() as db:
            run = db.get(SimulationRun, self.run.id)
            run.status = status
            run.speed = self.speed
            run.model_time_s = self.engine.time
            run.finished_at = utcnow()
            run.summary = self.engine.summary()
            db.commit()

    @staticmethod
    def _db_save_state(run_id: int, t: float, state: dict) -> None:
        with SessionLocal() as db:
            db.add(RunState(run_id=run_id, model_time_s=t, state=state))
            run = db.get(SimulationRun, run_id)
            run.model_time_s = t
            db.commit()


manager = SimulationManager()
