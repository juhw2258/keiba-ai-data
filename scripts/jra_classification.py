#!/usr/bin/env python3
"""JRA race-class label normalization shared by ability scoring.

This module classifies race classes only. It contains no opponent-level scoring,
rankings, or next-start tracking logic.
"""
import re

NAMED_GRADED_RACES = {
    "G1": (
        "フェブラリーS", "高松宮記念", "大阪杯", "桜花賞", "皐月賞",
        "天皇賞(春)", "天皇賞（春）", "NHKマイルC", "NHKマイルカップ",
        "ヴィクトリアマイル", "オークス", "優駿牝馬", "日本ダービー",
        "東京優駿", "安田記念", "宝塚記念", "スプリンターズS",
        "秋華賞", "菊花賞", "天皇賞(秋)", "天皇賞（秋）",
        "エリザベス女王杯", "マイルCS", "マイルチャンピオンシップ",
        "ジャパンC", "ジャパンカップ", "チャンピオンズC",
        "チャンピオンズカップ", "阪神JF", "阪神ジュベナイルフィリーズ",
        "朝日杯FS", "朝日杯フューチュリティS", "有馬記念", "ホープフルS",
    ),
    "G2": (
        "日経新春杯", "AJCC", "アメリカJCC", "東海S", "京都記念",
        "中山記念", "チューリップ賞", "フィリーズレビュー", "金鯱賞",
        "阪神大賞典", "日経賞", "ニュージーランドT", "NZT",
        "阪神牝馬S", "京王杯SC", "目黒記念", "札幌記念",
        "セントウルS", "ローズS", "ローズステークス", "紫苑S",
        "セントライト記念", "神戸新聞杯", "毎日王冠", "京都大賞典",
        "府中牝馬S", "富士S", "スワンS", "京王杯2歳S",
        "デイリー杯2歳S", "アルゼンチン共和国杯", "ステイヤーズS",
        "阪神C", "阪神カップ", "弥生賞", "弥生賞ディープインパクト記念",
        "青葉賞", "京都新聞杯", "目黒記念", "オールカマー",
        "札幌記念", "中山記念", "アイルランド", "アルゼンチン", "フローラS", "東スポ2歳S", "デイリー2S",
    ),
    "G3": (
        "中山金杯", "京都金杯", "シンザン記念", "フェアリーS",
        "京成杯", "きさらぎ賞", "クイーンC", "共同通信杯",
        "ダイヤモンドS", "ダイヤモンド", "小倉牝馬S", "クイーンS", "ラジNIK賞", "サウジRC", "阪急杯", "オーシャンS", "中山牝馬S",
        "ファルコンS", "フラワーC", "マーチS", "ダービー卿CT",
        "アンタレスS", "福島牝馬S", "新潟大賞典", "平安S",
        "毎日杯", "葵S", "エプソムC", "函館スプリントS", "ラジオNIKKEI賞",
        "CBC賞", "七夕賞", "函館記念", "中京記念", "関屋記念",
        "小倉記念", "キーンランドC", "新潟記念", "京成杯AH",
        "紫苑S", "シリウスS", "サウジアラビアRC", "アルテミスS",
        "ファンタジーS", "みやこS", "武蔵野S", "福島記念",
        "京都2歳S", "チャレンジC", "中日新聞杯", "カペラS",
        "ターコイズS", "ラジオNIKKEI賞", "アイビスサマーダッシュ",
        "ユニコーンS", "レパードS", "小倉2歳S", "札幌2歳S",
        "新潟2歳S", "函館2歳S", "京阪杯", "鳴尾記念",
    ),
}

# Many JRA special races omit the formal class in horse-profile summaries.
# These aliases cover common named 1-win/2-win/3-win races; unknown names remain
# neutral rather than being guessed.
NAMED_CLASS_RACES = {
    "LISTED": (
        "スイートピー", "まほろばS", "東風S", "ニューイヤー", "キャピタルS",
        "都大路S", "大阪城S", "オクトーバー", "アンドロメダ", "メトロポリタ",
        "朱鷺S", "安土城S", "谷川岳S", "新潟牝馬S", "アネモネS",
        "クロッカスS", "紅梅S", "オアシスS", "エニフS", "福島民友C",
        "グリーンCC", "大沼S", "仁川S", "ブラジルC", "萩ステークス",
        "橘ステークス",
    ),
    "OPEN": ("コスモス賞", "昇竜S", "名鉄杯", "三宮S"),
    "3WIN": (
        "日高S", "奥羽S", "晩秋S", "秋色S", "ユートピアS", "飛鳥S",
        "むらさき賞", "難波S", "六甲アイランドS", "サンタクロースS",
        "納屋橋S", "長岡S", "多摩川S", "フリーウェイS", "紅葉S",
        "豊明S", "オークランドサマー", "ポプラS", "三河S", "薩摩S",
    ),
    "2WIN": (
        "チバテレ杯", "摩周湖特別", "御宿特別", "tvk賞", "精進湖特別",
        "山中湖特別", "かもめ島特別", "五色沼特別", "茨城新聞杯",
        "松島特別", "HTB杯", "テレビ山梨杯", "羊ヶ丘特別", "尾張特別",
        "初凪賞", "中京日経賞", "西湖特別", "三鷹特別", "国立特別",
        "清里特別", "木更津特別", "駒場特別", "磐梯山特別", "鷹巣山特別", "北野特別", "堀川特別",
    ),
    "1WIN": (
        "柏崎特別", "赤松賞", "ベゴニア賞", "ひいらぎ賞", "黒松賞",
        "寒椿賞", "こうやまき賞", "万両賞", "つわぶき賞", "葉牡丹賞",
        "サフラン賞", "アスター賞", "紫菊賞", "りんどう賞",
    ),
}


def class_tier(summary: str) -> str:
    raw = str(summary or "")
    s = raw.upper().replace("Ｇ", "G").replace("Ⅰ", "I").replace("Ⅱ", "II").replace("Ⅲ", "III")
    # Match explicit grade tokens without confusing G1 with race numbers.
    if re.search(r"G\s*(?:1|I)(?![A-Z0-9])", s): return "G1"
    if re.search(r"G\s*(?:2|II)(?![A-Z0-9])", s): return "G2"
    if re.search(r"G\s*(?:3|III)(?![A-Z0-9])", s): return "G3"
    for tier, names in NAMED_GRADED_RACES.items():
        if any(name in raw for name in names): return tier
    for tier, names in NAMED_CLASS_RACES.items():
        if any(name in raw for name in names): return tier
    if "リステッド" in raw or re.search(r"(?<![A-Z])L(?![A-Z])", s): return "LISTED"
    if "オープン" in raw or re.search(r"(?<![A-Z])OP(?![A-Z])", s): return "OPEN"
    if re.search(r"3勝クラス|3勝ク|1600万", raw): return "3WIN"
    if re.search(r"2勝クラス|2勝ク|1000万", raw): return "2WIN"
    if re.search(r"1勝クラス|1勝ク|500万", raw): return "1WIN"
    if "未勝利" in raw: return "MAIDEN"
    if "新馬" in raw: return "DEBUT"
    return "UNKNOWN"


