from typing import Any

from app.providers.contracts import CoDesignProvider, AssistantProvider, EvaluatorProvider, ProviderOutput

__all__ = [
    "CoDesignProvider",
    "AssistantProvider",
    "EvaluatorProvider",
    "ProviderOutput",
    "get_codesign_provider",
    "get_assistant_provider",
    "get_evaluator_provider",
]


def __getattr__(name: str) -> Any:
    if name in {"get_codesign_provider", "get_assistant_provider", "get_evaluator_provider"}:
        from app.providers import registry

        return getattr(registry, name)
    raise AttributeError(name)
