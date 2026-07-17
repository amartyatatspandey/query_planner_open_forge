def compute_scoring(pins: list[dict], config: dict) -> dict:
    """
    pins: the list of pin dicts for one component, each containing a 'metrics'
          list of metric dicts with a 'status' field.
    config: the loaded scoring_config.json contents.
    Returns a dict matching the Scoring model: function_version, data_completeness, provenance_tier.
    """
    all_metrics = [
        metric
        for pin in pins
        for metric in pin.get("metrics", [])
    ]
    if not all_metrics:
        data_completeness = 0.0
    else:
        known_count = sum(
            1 for metric in all_metrics if metric.get("status") == "KNOWN"
        )
        data_completeness = known_count / len(all_metrics)

    return {
        "function_version": config["function_version"],
        "data_completeness": data_completeness,
        "provenance_tier": config["provenance_tier_default"],
    }
