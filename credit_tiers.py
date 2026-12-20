"""
信用利差分層 —— 看風險目前停在哪一層、往哪一層移動

資料：FRED ICE BofA 各評等 OAS（%）
  CCC 以下 BAMLH0A3HYC → 單 B BAMLH0A2HYB → BB BAMLH0A1HYBB → BBB BAMLC0A4CBBB
  參考：整體 HY BAMLH0A0HYM2

兩個尺度：
  方向：最新值 − 前一週（6～10 個交易日前那 5 筆）的中位數。用中位數，單日跳動不會誤判。
        bp 在不同層不可比（CCC 動 30bp 很平常、BBB 動 10bp 就不小），所以以「變動 %」判斷有沒有在動。
  高低：一年位置（近 252 個交易日的百分位）。

純函式、不連網；liquidity-dashboard（每日觀察）與 us-sector-weekly（資金足跡週報）共用同一份邏輯。
兩個 repo 各放一份相同的檔案：改門檻或規則時，兩邊一起改。
"""

TIER_RULES = {
    "move_pct": 5.0,     # 較前一週中位數擴大 ≥ 5% 才算「在動」
    "move_bp_min": 5.0,  # 且至少 5bp（避免低基期時一點點變動就超過 5%）
    "hot_pct": 80,       # 一年位置 ≥ 80% 視為高檔
    "year_n": 252,
    "heat_n": 60,        # 熱力圖顯示最近 60 個交易日
}

TIERS = [
    # id, FRED, 名稱, 層級說明
    ("ccc", "BAMLH0A3HYC", "CCC 以下", "最底層：最先出事、大眾最少看"),
    ("b", "BAMLH0A2HYB", "單 B", "中層：舉債擴張型企業（AI 資料中心新債多在這一帶）"),
    ("bb", "BAMLH0A1HYBB", "BB", "垃圾債頂層：整體 HY 的大部分權重"),
    ("bbb", "BAMLC0A4CBBB", "BBB", "投資等級底層：降評就變墮落天使"),
]
HY_REF = ("hy", "BAMLH0A0HYM2", "整體 HY", "大眾看的平均值（被 BB 權重拉低）")
FRED_IDS = [t[1] for t in TIERS] + [HY_REF[1]]

LAYER_TEXT = {
    0: ("平靜", "各層都沒有明顯擴大"),
    1: ("底層壓力", "只有 CCC 在擴大：風險還關在最底層，大眾指標看不到"),
    2: ("中層蔓延", "單 B 開始擴大：風險從底層往中層爬"),
    3: ("垃圾債頂層", "BB 也在擴大：整體 HY 會跟著上來，大眾開始看到"),
    4: ("投資等級", "BBB 也在擴大：風險進到投資等級，墮落天使與被迫賣出風險"),
}


def _median(xs):
    s = sorted(xs)
    n = len(s)
    return None if not n else (s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2)


def pct_rank(vals, x):
    """x 在 vals 中的百分位（0–100）"""
    if not vals:
        return None
    below = sum(1 for v in vals if v < x)
    eq = sum(1 for v in vals if v == x)
    return round((below + 0.5 * eq) / len(vals) * 100)


def week_change(s):
    """最新值 vs 前一週中位數 → (bp, %, 前一週中位數)"""
    if len(s) < 10:
        return None, None, None
    base = _median([v for _, v in s[-10:-5]])
    now = s[-1][1]
    bp = round((now - base) * 100, 1)
    pct = round((now / base - 1) * 100, 1) if base else None
    return bp, pct, round(base, 3)


def rolling_pct(s, n_show, n_year):
    """最近 n_show 天，每天在自己過去一年內的百分位"""
    out = []
    for i in range(max(0, len(s) - n_show), len(s)):
        win = [v for _, v in s[max(0, i - n_year + 1): i + 1]]
        out.append([s[i][0], pct_rank(win, s[i][1])])
    return out


def _gap(a, b):
    m = dict(b)
    return [[d, round(v - m[d], 3)] for d, v in a if d in m]


def _row(id_, name, desc, s, R):
    if not s:
        return {"id": id_, "name": name, "desc": desc, "value": None}
    bp, pct, base = week_change(s)
    yr = [v for _, v in s[-R["year_n"]:]]
    p1y = pct_rank(yr, s[-1][1])
    widen = pct is not None and pct >= R["move_pct"] and bp >= R["move_bp_min"]
    tight = pct is not None and pct <= -R["move_pct"] and bp <= -R["move_bp_min"]
    return {
        "id": id_, "name": name, "desc": desc, "value": s[-1][1], "date": s[-1][0],
        "base_week": base, "chg_bp": bp, "chg_pct": pct, "pct1y": p1y,
        "lo1y": min(yr), "hi1y": max(yr),
        "move": "widen" if widen else "tight" if tight else "flat",
        "hot": p1y is not None and p1y >= R["hot_pct"],
        "spark": [[d, round(v, 3)] for d, v in s[-130:]],
    }


def evaluate_tiers(series, R=TIER_RULES):
    """series: {FRED 代號: [[日期, 值], ...]}"""
    rows = [_row(id_, name, desc, series.get(sid) or [], R) for id_, sid, name, desc in TIERS]
    ref = _row(HY_REF[0], HY_REF[2], HY_REF[3], series.get(HY_REF[1]) or [], R)
    by = {r["id"]: r for r in rows}

    # 層與層之間的差距
    sid_of = {t[0]: t[1] for t in TIERS}
    gaps = []
    for a, b in (("ccc", "b"), ("b", "bb"), ("bb", "bbb")):
        g = _gap(series.get(sid_of[a]) or [], series.get(sid_of[b]) or [])
        if len(g) < 10:
            continue
        bp, pct, base = week_change(g)
        yr = [v for _, v in g[-R["year_n"]:]]
        gaps.append({"id": f"{a}_{b}", "name": f"{by[a]['name']} − {by[b]['name']}",
                     "value": g[-1][1], "chg_bp": bp, "pct1y": pct_rank(yr, g[-1][1])})

    # 判讀：最上面一層「在擴大」的是哪一層
    order = ["ccc", "b", "bb", "bbb"]
    widening = [k for k in order if by[k].get("move") == "widen"]
    level = order.index(widening[-1]) + 1 if widening else 0
    name, text = LAYER_TEXT[level]
    notes = []
    if level == 0 and by["ccc"].get("hot"):
        name, text = "底層高檔", "各層這週沒有明顯擴大，但 CCC 已在一年高檔：壓力停在最底層"
        level = 1
    g_cb = next((g for g in gaps if g["id"] == "ccc_b"), None)
    if g_cb and g_cb["chg_bp"] is not None and g_cb["chg_bp"] < 0 and by["b"].get("move") == "widen":
        notes.append("CCC 與單 B 的差距縮小，是因為單 B 擴大追上來，不是底層好轉（看起來縮小的陷阱）")
    if ref.get("value") is not None and by["ccc"].get("hot") and not ref.get("hot"):
        notes.append(f"整體 HY 一年位置只有 {ref['pct1y']}%，但 CCC 已到 {by['ccc']['pct1y']}%：平均值掩蓋了底層壓力")
    tightening = [by[k]["name"] for k in order if by[k].get("move") == "tight"]
    if tightening and not widening:
        notes.append("正在收斂：" + "、".join(tightening))

    heat = {id_: rolling_pct(series.get(sid) or [], R["heat_n"], R["year_n"]) for id_, sid in sid_of.items()}
    return {
        "level": level, "name": name, "text": text, "notes": notes,
        "widening": [by[k]["name"] for k in widening],
        "tiers": rows, "ref": ref, "gaps": gaps, "heat": heat,
        "rules": R,
    }
