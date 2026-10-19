from app.simulation.engine import SimulationEngine


def create_engine(config: dict, scenario: str, seed: int, mode: str) -> SimulationEngine:
    """Создаёт движок моделирования — модуль симуляции Баямана (src/stcs/core)."""
    from app.simulation.bayaman_engine import BayamanEngine

    return BayamanEngine(config, scenario, seed, mode)
