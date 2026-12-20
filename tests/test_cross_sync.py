"""跨領域同步度：python -m pytest tests/test_cross_sync.py"""
import os
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import cross_sync as cs  # noqa: E402

N = 160


def bdays(n=N, start=date(2026, 6, 1)):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


D = bdays()


def ser(vals):
    return [[D[i], v] for i, v in enumerate(vals)]


def flat(v):
    return ser([v] * N)


def jump(v0, v1, last=8):
    return ser([v0] * (N - last) + [v1] * last)


def run(**kw):
    base = dict(y2=flat(4.5), y10=flat(4.8), move=flat(90), tiers={"整體 HY": flat(3.5), "單 B": flat(4.0), "BB": flat(2.2), "BBB": flat(1.1)},
                sofr_iorb=flat(0.01), sofr99=flat(0.08), srf=flat(0.0), dxy=flat(100), usdjpy=flat(150), vix=flat(16), fg=flat(50),
                credit_result=None, mmf=None)
    base.update(kw)
    return cs.evaluate_sync(D, base["y2"], base["y10"], base["move"], base["tiers"], base["sofr_iorb"], base["sofr99"],
                            base["srf"], base["dxy"], base["usdjpy"], vix=base["vix"], fg=base["fg"],
                            credit_result=base["credit_result"], mmf_rows=base["mmf"])


def test_calm():
    r = run()
    assert r["n"] == 0 and r["light"] == "none" and r["quadrant"]["key"] == "normal"


def test_rates_only_is_not_sync():
    # 12/17–18 網友的情境：利率上升、信用收斂、資金平靜 → 1/4
    r = run(y10=jump(4.8, 5.0))
    assert r["n"] == 1 and r["light"] == "none"
    assert [d["on"] for d in r["domains"]] == [True, False, False, False]


def test_two_domains_three_days_yellow():
    r = run(y10=jump(4.8, 5.0, last=4), dxy=jump(100, 103, last=4))
    assert r["n"] == 2 and r["streak_ge2"] >= 3 and r["light"] == "yellow"


def test_three_domains_red_and_contagion_order():
    y10 = ser([4.8] * (N - 8) + [5.0] * 8)
    tiers = {"整體 HY": ser([3.5] * (N - 5) + [3.9] * 5), "單 B": flat(4.0), "BB": flat(2.2), "BBB": flat(1.1)}
    sofr_iorb = ser([0.01] * (N - 3) + [0.08] * 3)
    r = run(y10=y10, tiers=tiers, sofr_iorb=sofr_iorb)
    if cs.calendar_noise(D[-1]):
        return
    assert r["n"] == 3 and r["light"] == "red"
    assert r["contagion"].startswith("國債")


def test_funding_ignores_calendar_noise():
    assert cs.calendar_noise("2026-12-15") and cs.calendar_noise("2026-12-31") and not cs.calendar_noise("2026-12-10")
    on, why = cs.funding_flag("2026-12-31", [["2026-12-31", 0.2]], [], [], cs.SYNC_RULES)
    assert on is False


def test_yen_surge_counts_as_usd_domain():
    r = run(usdjpy=jump(162, 155))
    assert r["domains"][3]["on"] is True


def test_quadrants():
    assert run(vix=flat(32))["quadrant"]["key"] == "event"
    r = run(y10=jump(4.8, 5.0, last=4), dxy=jump(100, 103, last=4), fg=flat(80))
    assert r["quadrant"]["key"] == "complacent"


def test_flow_turn():
    # 先 3 領域同步惡化，之後回到 0 並維持；信用由上往下收斂；MMF 連兩週流出
    y10 = ser([4.8] * 100 + [5.1] * 20 + [5.1] * 40)
    dxy = ser([100] * 100 + [104] * 20 + [104] * 40)
    usdjpy = ser([150] * 100 + [144] * 20 + [144] * 40)
    credit = {"tiers": [{"id": "ccc", "move": "tight"}, {"id": "b", "move": "flat"}, {"id": "bb", "move": "tight"}, {"id": "bbb", "move": "flat"}]}
    mmf = [{"date": "2026-11-11", "total": 8000, "institutional": 4900},
           {"date": "2026-11-18", "total": 7980, "institutional": 4880},
           {"date": "2026-12-02", "total": 7950, "institutional": 4850}]
    tiers = {"整體 HY": ser([3.5] * 100 + [4.2] * 60), "單 B": flat(4.0), "BB": flat(2.2), "BBB": flat(1.1)}
    r = run(y10=y10, dxy=dxy, usdjpy=usdjpy, tiers=tiers, credit_result=credit, mmf=mmf)
    c = {x["id"]: x["on"] for x in r["turn"]["checks"]}
    assert c == {"1": True, "2": True, "3": True} and r["turn"]["on"] is True


def test_weekly_table():
    r = run(y10=jump(4.8, 5.0, last=4))
    t = cs.weekly_table(r, D[-5:])
    assert t["rows"][0]["days_on"] >= 3 and len(t["n"]) == 5
