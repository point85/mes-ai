from typing import Any

from mes.core.quality.sampling_calculations import calculate_variable
from mes.framework.plugin.base import MESPlugin


class VariableSamplingPlugin(MESPlugin):
    async def initialize(self, config: dict[str, Any]) -> None:
        pass

    async def start(self) -> None:
        pass

    async def stop(self) -> None:
        pass

    def get_adapter(self) -> Any:
        return calculate_variable
