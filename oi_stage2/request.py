from __future__ import annotations

import argparse
import json
import re
import unicodedata
from pathlib import Path
from urllib.parse import urlparse

RAKUTEN_TRACK_CODES = {
    "帯広": "03", "門別": "06", "盛岡": "10", "水沢": "11",
    "浦和": "18", "船橋": "19", "大井": "20", "川崎": "21",
    "金沢": "22", "笠松": "23", "名古屋": "24", "園田": "27",
    "姫路": "28", "高知": "31", "佐賀": "32",
}


def _norm(value):
    return unicodedata.normalize("NFKC", str(value or "")).strip()


def load_request(path):
    request = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(request, dict):
        raise ValueError("request JSONはオブジェクトである必要があります")
    request_id = _norm(request.get("request_id"))
    expected = request.get("expected")
    if not request_id or not isinstance(expected, dict):
        raise ValueError("request_id と expected が必要です")
    track = _norm(expected.get("track"))
    race_date = _norm(expected.get("race_date"))
    race_no = expected.get("race_no")
    if track not in RAKUTEN_TRACK_CODES:
        raise ValueError(f"未対応の競馬場です: {track or '未指定'}")
    if not re.fullmatch(r"20\\d{2}-\\d{2}-\\d{2}", race_date):
        raise ValueError("expected.race_date は YYYY-MM-DD で指定してください")
    try:
        race_no = int(race_no)
    except (TypeError, ValueError):
        raise ValueError("expected.race_no は1〜12の整数で指定してください")
    if not 1 <= race_no <= 12:
        raise ValueError("expected.race_no は1〜12の範囲で指定してください")

    has_url = bool(_norm(request.get("rakuten_url")))
    has_text = bool(_norm(request.get("race_card_text")))
    if has_url == has_text:
        raise ValueError("rakuten_url または race_card_text のどちらか一方だけを指定してください")

    if has_url:
        url = _norm(request["rakuten_url"])
        parsed = urlparse(url)
        match = re.search(r"/RACEID/(\\d{18})(?:/)?$", parsed.path)
        if parsed.scheme != "https" or parsed.netloc not in ("keiba.rakuten.co.jp", "www.keiba.rakuten.co.jp") or not match:
            raise ValueError("楽天競馬の18桁RACEID出馬表URLを指定してください")
        race_id = match.group(1)
        if race_id[:8] != race_date.replace("-", ""):
            raise ValueError("URL開催日とexpected.race_dateが一致しません")
        if race_id[8:10] != RAKUTEN_TRACK_CODES[track]:
            raise ValueError("URL競馬場とexpected.trackが一致しません")
        if int(race_id[-2:]) != race_no:
            raise ValueError("URL競走番号とexpected.race_noが一致しません")

    expected_count = expected.get("runner_count")
    if expected_count is not None and (not isinstance(expected_count, int) or expected_count < 1):
        raise ValueError("expected.runner_count は正の整数で指定してください")
    return request


def prepare_request(request_path, card_file, github_output):
    request = load_request(request_path)
    if request.get("rakuten_url"):
        kind = "url"
        value = _norm(request["rakuten_url"])
    else:
        kind = "card"
        Path(card_file).write_text(request["race_card_text"], encoding="utf-8")
        value = str(card_file)
    with Path(github_output).open("a", encoding="utf-8") as output:
        output.write(f"kind={kind}\\n")
        if kind == "url":
            output.write(f"url={value}\\n")
        else:
            output.write(f"card_file={value}\\n")


def validate_result(request_path, result_path, manifest_path):
    request = load_request(request_path)
    result = json.loads(Path(result_path).read_text(encoding="utf-8"))
    race = result.get("race") or {}
    expected = request["expected"]
    actual = {
        "track": _norm(race.get("track")),
        "race_date": _norm(race.get("race_date")),
        "race_no": int(race["race_no"]) if race.get("race_no") is not None else None,
    }
    for key in ("track", "race_date", "race_no"):
        wanted = int(expected[key]) if key == "race_no" else _norm(expected[key])
        if actual[key] != wanted:
            raise ValueError(
                f"対象レース不一致: {key}: expected={wanted!r}, actual={actual[key]!r}"
            )
    runners = race.get("runners") or []
    if not runners:
        raise ValueError("出走馬が0頭です。誤った出馬表または解析失敗として成果物を拒否します")
    numbers = [int(x["horse_number"]) for x in runners if x.get("horse_number") is not None]
    if len(numbers) != len(runners) or len(numbers) != len(set(numbers)):
        raise ValueError("馬番欠落または重複を検出したため成果物を拒否します")
    if expected.get("runner_count") is not None and len(runners) != expected["runner_count"]:
        raise ValueError(
            f"出走頭数不一致: expected={expected['runner_count']}, actual={len(runners)}"
        )
    manifest = {
        "request_id": request["request_id"],
        "expected": expected,
        "actual": actual,
        "runner_count": len(runners),
        "horse_numbers": numbers,
        "pipeline_status": result.get("status"),
        "assessment_status": result.get("assessment_status"),
        "source_url": race.get("source_url"),
    }
    Path(manifest_path).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return manifest


def main():
    parser = argparse.ArgumentParser(description="Immutable NAR Stage 2 request validation")
    sub = parser.add_subparsers(dest="command", required=True)
    prepare = sub.add_parser("prepare")
    prepare.add_argument("request")
    prepare.add_argument("--card-file", required=True)
    prepare.add_argument("--github-output", required=True)
    validate = sub.add_parser("validate")
    validate.add_argument("request")
    validate.add_argument("result")
    validate.add_argument("--manifest-out", required=True)
    args = parser.parse_args()
    if args.command == "prepare":
        prepare_request(args.request, args.card_file, args.github_output)
        print("request validated")
    else:
        manifest = validate_result(args.request, args.result, args.manifest_out)
        print(json.dumps(manifest, ensure_ascii=False))


if __name__ == "__main__":
    main()
