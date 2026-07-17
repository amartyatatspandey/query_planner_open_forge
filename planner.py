import json
import logging
from pathlib import Path

from .models import ComponentInfo, Pin, Scoring
from .scoring import compute_scoring

logger = logging.getLogger(__name__)

with open(Path(__file__).parent / "scoring_config.json") as _f:
    _DEFAULT_SCORING_CONFIG = json.load(_f)


def _found_result(
    guess: str,
    canonical_key: str,
    kg_data: dict,
    resolved_via: str,
    scoring_config: dict,
) -> ComponentInfo:
    raw_pins = kg_data[canonical_key]["pins"]
    pins = [Pin.model_validate(pin) for pin in raw_pins]
    scoring = Scoring.model_validate(compute_scoring(raw_pins, scoring_config))
    return ComponentInfo(
        component_guess=guess,
        found=True,
        resolved_via=resolved_via,
        pins=pins,
        scoring=scoring,
    )


def _not_found_result(guess: str) -> ComponentInfo:
    return ComponentInfo(
        component_guess=guess,
        found=False,
        resolved_via=None,
        pins=[],
        scoring=None,
    )


def plan_and_execute(
    component_guesses: list[str],
    kg_data: dict,
    alias_table: dict | None = None,
    scoring_config: dict | None = None,
) -> list[ComponentInfo]:
    if alias_table is None:
        alias_table = {}
    if scoring_config is None:
        scoring_config = _DEFAULT_SCORING_CONFIG

    results: list[ComponentInfo] = []
    seen: set[str] = set()

    for guess in component_guesses:
        if guess in seen:
            continue
        seen.add(guess)

        if guess in kg_data:
            results.append(
                _found_result(guess, guess, kg_data, "exact", scoring_config)
            )
            continue

        canonical = alias_table.get(guess)
        if canonical is not None:
            if canonical in kg_data:
                results.append(
                    _found_result(guess, canonical, kg_data, "alias", scoring_config)
                )
            else:
                logger.warning(
                    "Broken alias entry: %r maps to %r, which is absent from kg_data",
                    guess,
                    canonical,
                )
                results.append(_not_found_result(guess))
            continue

        results.append(_not_found_result(guess))

    return results
