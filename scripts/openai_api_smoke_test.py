#!/usr/bin/env python3
"""Fail-fast live check for the configured OpenAI Responses API connection."""
from __future__ import annotations

import argparse
import os

from openai_assistant_decisions import request_decision


def smoke_race() -> dict:
    return {
        "race_key": "api-smoke-test|JRA|0",
        "assistant_judgment_status": "pending",
        "stage_status": [],
        "assistant_handoff": {
            "race_identity": {
                "date": "api-smoke-test",
                "venue": "JRA",
                "race_number": 0,
            },
            "race_conditions": {"purpose": "API connectivity and JSON-schema validation only"},
            "race_shape": "API接続テスト",
            "all_horses": [
                {"horse_number": 1, "horse_name": "TEST_A"},
                {"horse_number": 2, "horse_name": "TEST_B"},
            ],
        },
    }


def validate_smoke_decision(decision: dict) -> None:
    expected = {"1", "2"}
    stage11 = decision["stage11"]
    stage12 = decision["stage12"]
    if not set(stage11["axis"]).issubset(expected) or len(stage11["axis"]) < 2:
        raise RuntimeError("OpenAI API smoke test returned invalid axis horse numbers")
    if set(stage12["purchase_order"]) != expected or len(stage12["purchase_order"]) != 2:
        raise RuntimeError("OpenAI API smoke test returned incomplete purchase_order")
    if set(stage12["marks"]) != expected:
        raise RuntimeError("OpenAI API smoke test returned incomplete marks")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default=os.environ.get("OPENAI_MODEL", "gpt-6-luna"))
    args = parser.parse_args()
    if not os.environ.get("OPENAI_API_KEY"):
        raise SystemExit("OPENAI_API_KEY is missing from GitHub Actions Secrets")
    if not args.model:
        raise SystemExit("OPENAI_MODEL is empty; set a valid model ID")
    decision = request_decision(smoke_race(), model=args.model)
    validate_smoke_decision(decision)
    print(f"OpenAI Responses API smoke test: PASS (model={args.model}, JSON schema=valid)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
