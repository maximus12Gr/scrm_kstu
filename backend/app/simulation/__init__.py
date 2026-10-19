from app.simulation.engine import SimulationEngine


def create_engine(network: dict, scenario: str, seed: int, mode: str) -> SimulationEngine:
    """Создаёт движок моделирования.

    Пока используется заглушка. Когда модуль симуляции будет готов,
    здесь нужно вернуть его класс, например:

        from simulation.core import Simulation
        return Simulation(network, scenario, seed, mode)
    """
    from app.simulation.stub_engine import StubEngine

    return StubEngine(network, scenario, seed, mode)
