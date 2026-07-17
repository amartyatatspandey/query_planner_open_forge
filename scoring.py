def compute_scoring(pins: list[dict], config: dict) -> dict:
    """
    pins: the list of pin dicts for one component, each containing a 'metric' with a 'status' field.
    config: the loaded scoring_config.json contents.
    Returns a dict matching the Scoring model: function_version, data_completeness, provenance_tier.
    """
    if not pins:
        data_completeness = 0.0
    else:
        known_count = sum(
            1 for pin in pins if pin.get("metric", {}).get("status") == "KNOWN"
        )
        data_completeness = known_count / len(pins)

    return {
        "function_version": config["function_version"],
        "data_completeness": data_completeness,
        "provenance_tier": config["provenance_tier_default"],
    }
