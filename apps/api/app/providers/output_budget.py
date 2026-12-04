def output_limit(model: str, budget: int) -> int:
    # Imported here so API startup under a non-LiteLLM provider does not load LiteLLM.
    from litellm.utils import get_bundled_model_cost_map

    limit = get_bundled_model_cost_map().get(model, {}).get("max_output_tokens")
    return min(budget, limit) if isinstance(limit, int) else budget
