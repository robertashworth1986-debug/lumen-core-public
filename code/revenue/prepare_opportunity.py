#!/usr/bin/env python3
"""Prepare one founder-review revenue packet from a non-confidential intake.

This command only qualifies facts and builds local review artifacts. It never
contacts a buyer, signs a scope, quotes a price, transfers data, or submits an
application. A SOW prefill is created only for the canonical scope_candidate
outcome; every other outcome returns the decision record without a SOW.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from evidence_mapper import map_evidence
from revenue_engine import evaluate
from sow_builder import build_sow_prefill


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_EVIDENCE_GRAPH = ROOT / "config" / "evidence_graph_v1.json"
PACKAGE_SCHEMA = "lumencore_revenue_review_package_v1"


def prepare_opportunity(
    opportunity: dict[str, Any], evidence_graph: dict[str, Any]
) -> dict[str, Any]:
    """Return a decision plus only the downstream artifacts it permits."""
    decision = evaluate(opportunity)
    result: dict[str, Any] = {
        "schema": PACKAGE_SCHEMA,
        "decision": decision,
        "external_action_performed": False,
    }

    if decision["outcome"] != "scope_candidate":
        result["next_action"] = decision["allowed_next_action"]
        return result

    evidence = map_evidence(decision, evidence_graph)
    sow_prefill = build_sow_prefill(opportunity, decision, evidence)
    result.update(
        {
            "evidence_map": evidence,
            "sow_prefill": sow_prefill,
            "next_action": "founder_review_only",
        }
    )
    return result


def _read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return value


def _write_new_file(path: Path, content: str) -> None:
    """Write to a new path only; never replace an existing review artifact."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(content)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Qualify one non-confidential opportunity and, only when it passes, "
            "prepare an evidence map and founder-review SOW prefill."
        )
    )
    parser.add_argument("opportunity", type=Path, help="non-confidential opportunity JSON")
    parser.add_argument(
        "--evidence-graph",
        type=Path,
        default=DEFAULT_EVIDENCE_GRAPH,
        help="evidence graph JSON (defaults to the repository graph)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="write the review package to a new file; stdout is used when omitted",
    )
    args = parser.parse_args()

    try:
        opportunity = _read_json(args.opportunity)
        evidence_graph = _read_json(args.evidence_graph)
        package = prepare_opportunity(opportunity, evidence_graph)
        rendered = json.dumps(package, indent=2, sort_keys=True, allow_nan=False) + "\n"
        if args.output:
            _write_new_file(args.output, rendered)
            print(f"Review package written: {args.output}")
        else:
            print(rendered, end="")
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Revenue review not prepared: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
