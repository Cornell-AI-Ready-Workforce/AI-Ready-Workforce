from importlib import import_module

from ..errors import LabError

REGISTRY = {name: f"scripts.prompt_lab.adapters.{name}" for name in ("assistant",)}


def get_adapter(agent: str):
    module = REGISTRY[agent]
    try:
        return import_module(module).ADAPTER
    except ModuleNotFoundError as error:
        if error.name == module:
            raise LabError("adapter_not_built") from None
        raise
