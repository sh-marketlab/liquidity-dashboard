"""
cross_sync.py 門檻回測 —— 黃／紅燈亮了之後，S&P 500 真的比較容易跌嗎？

用法：FRED_API_KEY=... python backtest_sync.py [--out 資料夾] [--horizon 20] [--dd 5]
輸出：report.md、result.json、days.csv（不含 ICE 原始利差）。只產生報告，不會改任何門檻。

兩個樣本：
  真實  信用用 ICE BofA 利差，與 cross_sync 完全相同。FRED 自 2026/4 起只給最近 3 年，所以樣本短。
  長期  2018/5 起（SOFR 2018/4 才有）。信用改用穆迪 BAA10Y 當代理，其他領域不變。

避免偷看未來：第 d 日的燈號只用 ≤ d 的資料，報酬從 d+1 日收盤起算（FRED 利差、SOFR 隔天才公布）。
每日判斷直接呼叫 cross_sync 的 *_flag；燈號規則在 lights() 重寫一份（逐日重跑 evaluate_sync 太慢），
tests/test_backtest_sync.py 會比對兩者一致。
"""
import argparse
import csv
import json
import math
import os
import sys
import time
from datetime import date

import cross_sync as cs

KEYS = [k for k, _, _ in cs.DOMAINS]
NAMES = {k: n for k, n, _ in cs.DOMAINS}
IORB_START = "2021-07-29"     # 之前用 IOER
SRF_START = "2021-07-29"      # SRF 設立日；之前 RPONTSYD 是臨時回購，每天都有量，不是同一種訊號
LONG_START = "2018-05-01"

# 敏感度：一次只動一個參數。現行值由 SYNC_RULES 讀，表內同值會自動略過
GRID = {
    "rate_up_bp": [10, 15, 20, 25, 30],
    "move_hot_pct": [70, 80, 90, 95],
    "credit_pct": [3.0, 5.0, 7.5, 10.0],
    "sofr_iorb": [0.03, 0.05, 0.08, 0.10],
    "sofr99_iorb": [0.10, 0.15, 0.20, 0.25],
    "srf_b": [1.0, 5.0, 10.0, 25.0],
    "dxy_up_pct": [1.5, 2.0, 2.5, 3.0],
    "jpy_up_pct": [2.0, 3.0, 4.0, 5.0],
    "yellow_days": [1, 2, 3, 5],
    "red_days_at_yellow_n": [3, 5, 8, 10],
    "red_n": [3, 4],
}
PARAM_DOMAIN = {"rate_up_bp": "rates", "move_hot_pct": "rates", "credit_pct": "credit", "sofr_iorb": "funding",
                "sofr99_iorb": "funding", "srf_b": "funding", "dxy_up_pct": "usd", "jpy_up_pct": "usd"}


# ---------------- 純計算 ----------------
def domain_flags(dates, S, R, only=None):
    """每個領域每天 True／False／None（None＝那天沒有資料）"""
    fn = {
        "rates": lambda d: cs.rates_flag(d, S["y2"], S["y10"], S["move"], R)[0],
        "credit": lambda d: cs.credit_flag(d, S["credit"], R)[0],
        "funding": lambda d: cs.funding_flag(d, S["sofr_iorb"], S["sofr99_iorb"], S["srf"], R)[0],
        "usd": lambda d: cs.usd_flag(d, S["dxy"], S["usdjpy"], R)[0],
    }
    return {k: [fn[k](d) for d in dates] for k in (only or KEYS)}


def live_flags(dates, S, R):
    """當晚 23:00 UTC 跑的時候看到的：2Y（財政部當天公布）、MOVE、SRF、匯率有當天的；
    10Y（FRED）、信用利差、SOFR 要隔一個工作日，與 evaluate_sync 一樣沿用前一個交易日。"""
    late = {"10Y", "SOFR", "SOFR 99 百分位"} | set(S["credit"])
    out = {k: [] for k in KEYS}
    for i, d in enumerate(dates):
        e = dates[i - 1] if i else None
        f = cs.day_flags(d, S, R, lambda nm, s: (e if nm in late else d) if s else None)
        for k in KEYS:
            out[k].append(f[k]["on"])
    return out


def counts(flags):
    return [sum(1 for k in KEYS if flags[k][i]) for i in range(len(flags[KEYS[0]]))]


def lights(ns, R, today=None):
    """與 evaluate_sync 的燈號規則一致。today[i]：第 i 天當晚看到的同步度（之前各天用完整值）。"""
    cap = R["n_days"] + R["turn_lookback"]
    out, full = [], 0
    for i, n in enumerate(ns):
        t = n if today is None else today[i]
        s = min(full + 1, cap) if t >= R["yellow_n"] else 0
        if t >= R["red_n"] or s >= R["red_days_at_yellow_n"]:
            out.append("red")
        elif s >= R["yellow_days"]:
            out.append("yellow")
        else:
            out.append("info" if t >= R["yellow_n"] else "none")
        full = full + 1 if n >= R["yellow_n"] else 0
    return out


def forward(dates, spx, h):
    """每天 → (之後 h 日報酬 %, 之後 h 日相對進場價的最大跌幅 %)。進場＝d 之後第一個交易日收盤。"""
    ds, vs = [d for d, _ in spx], [v for _, v in spx]
    out, j = [], 0
    for d in dates:
        while j < len(ds) and ds[j] <= d:
            j += 1
        if j + h >= len(vs):
            out.append(None)
            continue
        p = vs[j]
        out.append(((vs[j + h] / p - 1) * 100, (min(vs[j:j + h + 1]) / p - 1) * 100))
    return out


def episodes(on, gap=5):
    """連續亮燈併成一次（中間熄燈 ≤ gap 日視為同一次）→ [(起, 迄)] 索引"""
    out = []
    for i, x in enumerate(on):
        if x:
            if out and i - out[-1][1] <= gap + 1:
                out[-1][1] = i
            else:
                out.append([i, i])
    return [tuple(x) for x in out]


def drawdown_events(spx, th):
    """S&P 500 從高點跌 ≥ th% 的事件 → [(高點日, 跌破日, 谷底日, 跌幅%)]；從谷底反彈 ≥ th% 後才算結束"""
    out, pk, ev = [], None, None
    for d, v in spx:
        if ev is None:
            if pk is None or v >= pk[1]:
                pk = (d, v)
            elif (v / pk[1] - 1) * 100 <= -th:
                ev = [pk, d, (d, v)]
        else:
            if v < ev[2][1]:
                ev[2] = (d, v)
            elif (v / ev[2][1] - 1) * 100 >= th:
                out.append((ev[0][0], ev[1], ev[2][0], (ev[2][1] / ev[0][1] - 1) * 100))
                ev, pk = None, (d, v)
    if ev:
        out.append((ev[0][0], ev[1], ev[2][0], (ev[2][1] / ev[0][1] - 1) * 100))
    return out


def wilson(k, n, z=1.96):
    if not n:
        return None
    p, q = k / n, 1 + z * z / n
    c, w = p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (c - w) / q * 100, (c + w) / q * 100


def stats(idx, fwd, dd):
    xs = [fwd[i] for i in idx if fwd[i] is not None]
    if not xs:
        return {"n": 0, "hit": 0, "rate": None, "ret": None, "ci": None}
    k = sum(1 for _, m in xs if m <= -dd)
    return {"n": len(xs), "hit": k, "rate": k / len(xs) * 100, "ret": sum(r for r, _ in xs) / len(xs), "ci": wilson(k, len(xs))}


def recall(events, dates, on, lead=10):
    """事件高點前 lead 個交易日～跌破當天，有沒有亮燈"""
    rows = []
    for pk, br, tr, depth in events:
        i0 = next((i for i, d in enumerate(dates) if d >= pk), None)
        if i0 is None or pk < dates[0]:
            continue
        first = next((dates[i] for i in range(max(0, i0 - lead), len(dates)) if dates[i] <= br and on[i]), None)
        late = next((dates[i] for i in range(i0, len(dates)) if br < dates[i] <= tr and on[i]), None)
        rows.append({"peak": pk, "breach": br, "trough": tr, "depth": depth, "first": first, "late": None if first else late})
    return rows


def summarize(dates, lt, fwd, events, dd):
    warn = [x in ("yellow", "red") for x in lt]
    eps = episodes(warn)
    rec = recall(events, dates, warn)
    mid = len(dates) // 2
    return {
        "warn_share": sum(warn) / len(warn) * 100,
        "by_light": {k: {"share": lt.count(k) / len(lt) * 100, **stats([i for i, x in enumerate(lt) if x == k], fwd, dd)}
                     for k in ("none", "info", "yellow", "red")},
        "base": stats(range(len(dates)), fwd, dd),
        "ep": stats([a for a, _ in eps], fwd, dd),
        "ep_halves": [stats([a for a, _ in eps if a < mid], fwd, dd), stats([a for a, _ in eps if a >= mid], fwd, dd)],
        "episodes": [{"start": dates[a], "end": dates[b], "red": "red" in lt[a:b + 1],
                      "ret": fwd[a][0] if fwd[a] else None, "mdd": fwd[a][1] if fwd[a] else None} for a, b in eps],
        "recall": rec, "caught": sum(1 for r in rec if r["first"]),
    }


def sensitivity(dates, S, base_flags, fwd, events, dd):
    rows, R0 = [], cs.SYNC_RULES
    for p, vals in GRID.items():
        for v in sorted(set(vals) | {R0[p]}):
            R = dict(R0, **{p: v})
            fl = base_flags
            if p in PARAM_DOMAIN and v != R0[p]:
                k = PARAM_DOMAIN[p]
                fl = dict(base_flags, **domain_flags(dates, S, R, [k]))
            s = summarize(dates, lights(counts(fl), R), fwd, events, dd)
            rows.append({"param": p, "value": v, "current": v == R0[p], "warn_share": s["warn_share"], "ep": s["ep"],
                         "halves": s["ep_halves"], "caught": s["caught"], "events": len(s["recall"])})
    return rows


def better(row, cur, min_ep=8):
    """夠格「值得考慮」：命中率在前後半段都高於現行、抓到的事件不減少、每半段至少 min_ep 次"""
    for a, b in zip(row["halves"], cur["halves"]):
        if a["n"] < min_ep or a["rate"] is None or b["rate"] is None or a["rate"] <= b["rate"]:
            return False
    return row["caught"] >= cur["caught"]


def run_sample(name, dates, S, spx, h, dd, ev_th):
    R = cs.SYNC_RULES
    flags = domain_flags(dates, S, R)
    ns = counts(flags)
    lt = lights(ns, R)
    lf = live_flags(dates, S, R)
    lt_live = lights(ns, R, today=counts(lf))
    fwd = forward(dates, spx, h)
    events = [e for e in drawdown_events(spx, ev_th) if e[0] >= dates[0]]
    res = {"name": name, "from": dates[0], "to": dates[-1], "days": len(dates), **summarize(dates, lt, fwd, events, dd)}
    res["domains"] = {k: {"share": sum(1 for x in flags[k] if x) / len(dates) * 100,
                          "missing": sum(1 for x in flags[k] if x is None),
                          **stats([a for a, _ in episodes(flags[k])], fwd, dd)} for k in KEYS}
    w = ("yellow", "red")
    res["live"] = {"full_warn": sum(x in w for x in lt), "live_warn": sum(x in w for x in lt_live),
                   "full_red": lt.count("red"), "live_red": lt_live.count("red"),
                   "missed": sum(a in w and b not in w for a, b in zip(lt, lt_live)),
                   "extra": sum(b in w and a not in w for a, b in zip(lt, lt_live))}
    res["grid"] = sensitivity(dates, S, flags, fwd, events, dd)
    rows = [{"date": d, "n": ns[i], "light": lt[i], "light_live": lt_live[i],
             **{k: {True: 1, False: 0, None: ""}[flags[k][i]] for k in KEYS},
             "fwd_ret": round(fwd[i][0], 2) if fwd[i] else "", "fwd_mdd": round(fwd[i][1], 2) if fwd[i] else ""}
            for i, d in enumerate(dates)]
    return res, rows


# ---------------- 報告 ----------------
def pc(x, s=False):
    return "—" if x is None else (f"{x:+.1f}%" if s else f"{x:.0f}%")


def rate(s):
    return "—" if not s["n"] else f"{s['rate']:.0f}%（{s['hit']}/{s['n']}，95% 區間 {s['ci'][0]:.0f}–{s['ci'][1]:.0f}%）"


def report(samples, h, dd, ev_th, quality, notes):
    L = ["# cross_sync 門檻回測", "",
         f"「命中」＝亮燈隔日起 {h} 個交易日內，S&P 500 最多曾跌 ≥ {dd:g}%。「事件」＝S&P 500 從高點跌 ≥ {ev_th:g}%。"
         "連續亮燈算一次（中間熄燈 ≤ 5 日併計）。", ""]
    L += [f"> ⚠️ {n}" for n in notes] + ([""] if notes else [])
    L += ["## 總覽", "", "| 樣本 | 期間 | 黃＋紅占比 | 亮燈次數 | 亮燈後命中率 | 任意一天的命中率 | 亮燈後平均報酬 | 任意一天平均報酬 | 事件抓到 |",
          "|---|---|---|---|---|---|---|---|---|"]
    for s in samples:
        L.append(f"| {s['name']} | {s['from']}～{s['to']} | {pc(s['warn_share'])} | {len(s['episodes'])} | {rate(s['ep'])} | "
                 f"{pc(s['base']['rate'])} | {pc(s['ep']['ret'], 1)} | {pc(s['base']['ret'], 1)} | {s['caught']}/{len(s['recall'])} |")
    for s in samples:
        L += ["", f"## {s['name']}", "", "### 各燈號（以天計；相鄰日期高度重疊，只看相對高低）", "", "| 燈號 | 天數占比 | 命中率 | 平均報酬 |", "|---|---|---|---|"]
        for k, x in s["by_light"].items():
            L.append(f"| {cs.LIGHT_NAME[k]} | {pc(x['share'])} | {pc(x['rate'])} | {pc(x['ret'], 1)} |")
        L += ["", "### 單一領域（以次計）", "", "| 領域 | 惡化天數占比 | 缺資料天數 | 命中率 | 平均報酬 |", "|---|---|---|---|---|"]
        for k, x in s["domains"].items():
            L.append(f"| {NAMES[k]} | {pc(x['share'])} | {x['missing']} | {rate(x)} | {pc(x['ret'], 1)} |")
        v = s["live"]
        L += ["", "### 當晚實際看得到的燈號", "",
              "每天 23:00 UTC 執行時，當天的 ICE 利差、SOFR、FRED 10Y 還沒公布，先沿用前一個交易日的判斷，隔天再更正。", "",
              "| | 資料到齊 | 當晚 |", "|---|---|---|", f"| 黃＋紅 天數 | {v['full_warn']} | {v['live_warn']} |",
              f"| 紅燈天數 | {v['full_red']} | {v['live_red']} |", "", f"該亮黃／紅、當晚卻沒亮：**{v['missed']} 天**；當晚亮了、資料到齊後不該亮：**{v['extra']} 天**。"]
        L += ["", "### 大跌事件", "", "| 高點 | 跌破日 | 谷底 | 跌幅 | 首次亮燈 |", "|---|---|---|---|---|"]
        for r in s["recall"]:
            L.append(f"| {r['peak']} | {r['breach']} | {r['trough']} | {r['depth']:.1f}% | "
                     f"{r['first'] or ('太晚：' + r['late'] if r['late'] else '沒亮')} |")
        L += ["", "### 每次亮燈", "", "| 起 | 迄 | 最高 | 之後報酬 | 之後最大跌幅 |", "|---|---|---|---|---|"]
        for e in s["episodes"]:
            L.append(f"| {e['start']} | {e['end']} | {'紅' if e['red'] else '黃'} | {pc(e['ret'], 1)} | {pc(e['mdd'], 1)} |")
        L += ["", "### 敏感度（一次只動一個門檻）", "", "| 參數 | 值 | 黃＋紅占比 | 亮燈次數 | 命中率 | 前半／後半 | 事件抓到 | |", "|---|---|---|---|---|---|---|---|"]
        cur = {r["param"]: r for r in s["grid"] if r["current"]}
        good = []
        for r in s["grid"]:
            ok = not r["current"] and better(r, cur[r["param"]])
            if ok:
                good.append(f"`{r['param']}` → {r['value']:g}")
            a, b = r["halves"]
            L.append(f"| `{r['param']}` | {r['value']:g} | {pc(r['warn_share'])} | {r['ep']['n']} | {pc(r['ep']['rate'])} | {pc(a['rate'])}／{pc(b['rate'])} | "
                     f"{r['caught']}/{r['events']} | {'**現行**' if r['current'] else ('值得考慮' if ok else '')} |")
        L += ["", "值得考慮（前後半段命中率都高於現行、抓到的事件不減少、每半段 ≥ 8 次）：" + ("、".join(good) if good else "**沒有**，現行門檻不用改。"),
              "測了很多組，「值得考慮」仍可能是運氣，改之前先看它多抓或少抓了哪幾次。" if good else ""]
    L += ["", "## 資料品質", "", "| 序列 | 起 | 迄 | 筆數 | 對到交易日 |", "|---|---|---|---|---|"]
    L += [f"| {q['name']} | {q['from']} | {q['to']} | {q['n']} | {pc(q['match'])} |" for q in quality]
    return "\n".join(L) + "\n"


# ---------------- 抓資料 ----------------
def load():
    import fetch_watch as fw
    if not fw.FRED_KEY:
        sys.exit("錯誤: 未設定 FRED_API_KEY")

    def get(label, fn, *a, need=True, **kw):
        for t in range(3):
            try:
                s = sorted(fn(*a, **kw))
                if s:
                    print(f"  {label}: {len(s)} 筆，{s[0][0]}～{s[-1][0]}")
                    return s
            except Exception as e:  # noqa: BLE001
                print(f"  {label} 第 {t + 1} 次失敗: {type(e).__name__}")   # 不印訊息：FRED 網址含 key
            time.sleep(3 * (t + 1))
        if need:
            sys.exit(f"錯誤: {label} 抓不到，不產生殘缺的回測")
        return []

    def p99():
        data = json.loads(fw.http_get("https://markets.newyorkfed.org/api/rates/secured/sofr/search.json"
                                      f"?startDate=2018-04-01&endDate={fw.TODAY.isoformat()}"))
        out = []
        for r in data["refRates"]:
            try:
                out.append([r["effectiveDate"], float(r["percentPercentile99"])])
            except (KeyError, TypeError, ValueError):   # 少數日期 NY Fed 沒給數字（例如 "NA"）
                pass
        return out

    F = {k: get(k, fw.fred, k, years=10) for k in ("DGS2", "DGS10", "SOFR", "IORB", "IOER", "RPONTSYD", "BAA10Y",
                                                 "BAMLH0A0HYM2", "BAMLH0A2HYB", "BAMLH0A1HYBB", "BAMLC0A4CBBB")}
    Y = {k: get(k, fw.yahoo, k, "10y") for k in ("^MOVE", "DX-Y.NYB", "JPY=X", "^GSPC")}
    s99 = get("SOFR 99 百分位", p99)
    floor = [x for x in F["IOER"] if x[0] < IORB_START] + [x for x in F["IORB"] if x[0] >= IORB_START]

    def less_floor(s):
        m = fw._ffill_on(floor, [d for d, _ in s])
        return [[d, round(v - m[d], 4)] for d, v in s if m.get(d) is not None]

    # 還沒收完的當日 K 棒不用
    spx = [x for x in Y["^GSPC"] if x[0] < fw.TODAY.isoformat()]
    S = {"y2": F["DGS2"], "y10": F["DGS10"], "move": Y["^MOVE"], "sofr_iorb": less_floor(F["SOFR"]), "sofr99_iorb": less_floor(s99),
         "srf": [x for x in F["RPONTSYD"] if x[0] >= SRF_START], "dxy": Y["DX-Y.NYB"], "usdjpy": Y["JPY=X"]}
    ice = {"整體 HY": F["BAMLH0A0HYM2"], "單 B": F["BAMLH0A2HYB"], "BB": F["BAMLH0A1HYBB"], "BBB": F["BAMLC0A4CBBB"]}
    return S, ice, {"BAA10Y": F["BAA10Y"]}, spx


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="backtest_out")
    ap.add_argument("--horizon", type=int, default=20)
    ap.add_argument("--dd", type=float, default=5)
    ap.add_argument("--event", type=float, default=7)
    a = ap.parse_args()
    if a.horizon < 1 or a.dd <= 0 or a.event <= 0:
        sys.exit("錯誤: horizon、dd、event 必須大於 0")
    S, ice, proxy, spx = load()
    trading = {d for d, _ in spx}
    all_dates = [d for d, _ in S["y2"] if d in trading]
    ice_from = max(s[0][0] for s in ice.values())
    ice_dates = [d for d in all_dates if d >= ice_from][10:]     # 前 9 筆算不出前一週中位數
    long_dates = [d for d in all_dates if d >= LONG_START]

    samples, notes = [], []
    res, rows = run_sample("真實（ICE 利差）", ice_dates, dict(S, credit=ice), spx, a.horizon, a.dd, a.event)
    samples.append(res)
    res2, rows2 = run_sample("長期（信用＝BAA10Y 代理）", long_dates, dict(S, credit=proxy), spx, a.horizon, a.dd, a.event)
    samples.append(res2)

    # 代理和真實信用訊號像不像
    R = cs.SYNC_RULES
    x = [cs.credit_flag(d, ice, R)[0] for d in ice_dates]
    y = [cs.credit_flag(d, proxy, R)[0] for d in ice_dates]
    both = sum(1 for p, q in zip(x, y) if p and q)
    notes.append(f"真實樣本只有 {len(ice_dates)} 個交易日、{len(res['recall'])} 次大跌事件，命中率的誤差很大。")
    notes.append(f"BAA10Y 代理只是近似：重疊期間 ICE 信用惡化 {sum(map(bool, x))} 天、代理 {sum(map(bool, y))} 天，同一天都亮 {both} 天。"
                 "長期樣本的信用領域與 `credit_pct` 結果只能當參考。")

    def q(name, s):
        ds, span = {d for d, _ in s}, [d for d in all_dates if s[0][0] <= d <= s[-1][0] and d >= LONG_START]
        return {"name": name, "from": s[0][0], "to": s[-1][0], "n": len(s),
                "match": sum(d in ds for d in span) / len(span) * 100 if span else None}
    quality = [q(n, s) for n, s in [(k, v) for k, v in S.items()] + list(ice.items()) + list(proxy.items()) + [("S&P 500", spx)]]
    wd = {}
    miss = {d for d, _ in S["usdjpy"]}
    for d in long_dates:
        if d not in miss:
            k = "一二三四五"[date.fromisoformat(d).weekday()]
            wd[k] = wd.get(k, 0) + 1
    if wd:
        notes.append("USD/JPY 對不到交易日的星期分布：" + "、".join(f"週{k} {v} 天" for k, v in sorted(wd.items(), key=lambda t: -t[1])) + "（那幾天日圓訊號等於關閉）。")

    os.makedirs(a.out, exist_ok=True)
    md = report(samples, a.horizon, a.dd, a.event, quality, notes)
    with open(os.path.join(a.out, "report.md"), "w", encoding="utf-8") as fh:
        fh.write(md)
    with open(os.path.join(a.out, "result.json"), "w", encoding="utf-8") as fh:
        json.dump({"rules": cs.SYNC_RULES, "args": vars(a), "notes": notes, "samples": samples, "quality": quality}, fh, ensure_ascii=False, indent=1)
    with open(os.path.join(a.out, "days.csv"), "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, ["sample"] + list(rows[0]))
        w.writeheader()
        for nm, rr in (("真實", rows), ("長期", rows2)):
            w.writerows({"sample": nm, **r} for r in rr)
    print(md)


if __name__ == "__main__":
    main()
