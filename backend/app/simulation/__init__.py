from app.simulation.engine import SimulationEngine


def create_engine(network: dict, scenario: str, seed: int, mode: str) -> SimulationEngine:
    """Создаёт фиксированный движок этапа 20 %."""
    from app.simulation.traffic_engine import TrafficEngine

    return TrafficEngine(network, scenario, seed, mode)
