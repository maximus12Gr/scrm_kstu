"""Интерфейс модуля симуляции, с которым работает серверная часть.

Модуль симуляции Баямана подключён через адаптер
app/simulation/bayaman_engine.py, который реализует эти методы.

Формат состояния, которое возвращает get_state(), описан в README
(раздел «Формат состояния»).
"""

from typing import Protocol


class SimulationEngine(Protocol):
    time: float  # модельное время, с

    def step(self, dt: float) -> None:
        """Продвинуть модель на dt секунд модельного времени."""

    def get_state(self) -> dict:
        """Текущее состояние сети для интерфейса и для сохранения в БД."""

    @property
    def finished(self) -> bool:
        """True, когда сценарий закончился (время модели >= длительности)."""

    def summary(self) -> dict:
        """Итоговые показатели запуска."""
