from app.simulation.engine import SimulationEngine


def create_engine(network: dict, scenario: str, seed: int, mode: str,
                  green_wave_corridor: list[str] | None = None) -> SimulationEngine:
    """Создаёт движок дорожной сети с выбранным режимом сигналов."""
    from app.simulation.traffic_engine import TrafficEngine

    return TrafficEngine(network, scenario, seed, mode, green_wave_corridor)
