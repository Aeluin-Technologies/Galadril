"""Wire the supported scientific methods for a scenario deployment."""

from amarth.scenario_contract import Simulator
from amarth.simulators.forecast import ConditionalForecast
from amarth.simulators.queue import ServiceQueue
from amarth.simulators.structural import CausalResponse


def scientific_methods() -> tuple[Simulator, ...]:
    """Supply trusted scientific implementations for composition by the host."""
    return (
        ServiceQueue(),
        CausalResponse("intervention"),
        CausalResponse("counterfactual"),
        ConditionalForecast(),
    )
