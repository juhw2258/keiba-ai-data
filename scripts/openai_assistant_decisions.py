#!/usr/bin/env python3
"""OpenAI Responses API adapter for the Oakes AI stages 10-12.

The API key and model are supplied only through environment variables. This
module never writes credentials or sends requests unless explicitly invoked.
"""
from __future__ import annotations

import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


DECISION_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "race_key": {"type": "string"},
        "stage10": {
            "type": "object", "additionalProperties": False,
            "properties": {
                "integrated_assessment": {"type": "string"},
                "race_confidence_grade": {"type": "string", "enum": ["A", "B", "C", "保留"]},
                "race_shape": {"type": "string"},
            },
            "required": ["integrated_assessment", "race_confidence_grade", "race_shape"],
        },
        "stage11": {
            "type": "object", "additionalProperties": False,
            "properties": {
                "axis": {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 4},
                "expected_value_s": {"type": ["string", "null"]},
                "win_bet": {"type": ["string", "null"]},
                "hole_s": {"type": ["string", "null"]},
                "one_change_longshot": {"type": ["string", "null"]},
                "pico": {"type": "array", "items": {"type": "string"}, "maxItems": 5},
                "secondary": {"type": "array", "items": {"type": "string"}, "maxItems": 6},
            },
            "required": ["axis", "expected_value_s", "win_bet", "hole_s",
                         "one_change_longshot", "pico", "secondary"],
        },
        "stage12": {
            "type": "object", "additionalProperties": False,
            "properties": {
                "purchase_order": {"type": "array", "items": {"type": "string"}},
                "buy_cutoff_after": {"type": "integer", "minimum": 0, "maximum": 6},
                "marks": {
                    "type": "array",
                    "items": {
                        "type": "object", "additionalProperties": False,
                        "properties": {
                            "horse_number": {"type": "string"},
                            "mark": {"type": "string", "enum": ["◎", "○", "▲", "△", "☆", "消", ""]},
                        },
                        "required": ["horse_number", "mark"],
                    },
                },
                "conclusion": {"type": "string"},
            },
            "required": ["purchase_order", "buy_cutoff_after", "marks", "conclusion"],
        },
    },
    "required": ["race_key", "stage10", "stage11", "stage12"],
}

SYSTEM_PROMPT = """あなたは競馬予想システム「新オークスAI」の最終判断担当です。
入力されたレース情報だけを根拠に、工程⑩総合評価、⑪役割選定、⑫最終印・購入判断を行ってください。
優先順位は能力→展開→馬場バイアス補正→オッズ期待値です。
能力順位の上から機械的に印を付けず、全頭の過去走平均・最高点・過去対戦レベル・調教・脚質・展開・馬場・条件適性・オッズを確認してください。
過去走最高点は一発の能力を示す材料として必ず参照します。調教点は能力ランキングに混ぜず、独立した役割判断材料として使います。
軸は2〜4頭。期待値S・単勝評価・穴S・一変大穴は各1頭以下で、該当なしを許します。ピコ型は最大5頭、紐は最大6頭です。役割重複を許可します。
紐は能力順位順に選ばず、今回条件で馬券圏内に入る可能性を比較します。
購入順は全出走馬を重複なく並べ、購入境界は最大6頭。7頭以上は絶対に購入対象にしません。
モデル確率が未校正なら、期待値S・穴Sを認定しません。オッズや確率など必要データが欠ける場合も認定しません。
データにない事実、調教評価、馬場傾向、対戦実績を捏造しないでください。不確実な場合は評価を下げ、理由を明記してください。
出力は指定JSONスキーマに厳密に従ってください。purchase_orderとmarksには全出走馬を正確に1回ずつ含め、馬番は文字列で出力してください。
"""

def _extract_output_text(response):
    chunks = []
    for item in response.get("output", []):
        if item.get("type") != "message":
            continue
        for part in item.get("content", []):
            if part.get("type") == "output_text" and isinstance(part.get("text"), str):
                chunks.append(part["text"])
            elif part.get("type") == "refusal":
                raise RuntimeError("OpenAI model refused the race decision request")
    if not chunks:
        raise RuntimeError("OpenAI Responses API returned no structured output text")
    return "".join(chunks)


def request_decision(race, api_key=None, model=None, opener=urlopen):
    if api_key is None:
        api_key = os.environ.get("OPENAI_API_KEY")
    if model is None:
        model = os.environ.get("OPENAI_MODEL")
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY is required for --assistant-api")
    try:
        api_key.encode("ascii")
    except UnicodeEncodeError as exc:
        raise RuntimeError(
            "OPENAI_API_KEY must contain the actual OpenAI API token only; "
            "replace the GitHub Secret value (do not enter a description or Japanese placeholder)."
        ) from exc
    if not model:
        raise RuntimeError("OPENAI_MODEL is required for --assistant-api")
    try:
        model.encode("ascii")
    except UnicodeEncodeError as exc:
        raise RuntimeError("OPENAI_MODEL must be an ASCII model ID such as gpt-6-luna") from exc

    handoff = race.get("assistant_handoff") or {}
    payload = {
        "race_identity": handoff.get("race_identity"),
        "race_conditions": handoff.get("race_conditions"),
        "race_shape": handoff.get("race_shape"),
        "pace_forecast": handoff.get("pace_forecast"),
        "official_track_conditions": handoff.get("official_track_conditions"),
        "track_bias": handoff.get("track_bias"),
        "confidence_inputs": handoff.get("confidence_inputs"),
        "stage_status": race.get("stage_status"),
        "all_horses": handoff.get("all_horses", race.get("ranking", [])),
        "advisory_candidate_signals": handoff.get("advisory_candidate_signals"),
    }
    request_body = {
        "model": model,
        "store": False,
        "reasoning": {"effort": "high"},
        "input": [
            {"role": "system", "content": [{"type": "input_text", "text": SYSTEM_PROMPT}]},
            {"role": "user", "content": [{"type": "input_text", "text": json.dumps(payload, ensure_ascii=False)}]},
        ],
        "text": {
            "format": {
                "type": "json_schema",
                "name": "oakes_race_decision",
                "strict": True,
                "schema": DECISION_SCHEMA,
            },
            "verbosity": "low",
        },
        "max_output_tokens": 5000,
    }
    req = Request(
        "https://api.openai.com/v1/responses",
        data=json.dumps(request_body, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with opener(req, timeout=180) as response:
            raw = response.read().decode("utf-8")
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"OpenAI API HTTP {exc.code}: {detail[:2000]}") from exc
    except URLError as exc:
        raise RuntimeError(f"OpenAI API connection failed: {exc}") from exc

    parsed = json.loads(raw)
    if parsed.get("status") != "completed":
        raise RuntimeError(f"OpenAI response did not complete: {parsed.get('status')}")
    decision = json.loads(_extract_output_text(parsed))
    decision["stage12"]["marks"] = {
        str(item["horse_number"]): item["mark"] for item in decision["stage12"]["marks"]
    }
    expected_key = race.get("race_key")
    if decision.get("race_key") != expected_key:
        raise RuntimeError(f"OpenAI decision race_key mismatch: expected {expected_key}")
    return decision


def generate_decisions(races, api_key=None, model=None, opener=urlopen):
    decisions = []
    for race in races:
        if race.get("assistant_judgment_status") == "complete":
            continue
        decisions.append(request_decision(race, api_key=api_key, model=model, opener=opener))
    return decisions
