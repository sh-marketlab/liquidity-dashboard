"""門檻回測：python -m pytest tests/test_backtest_sync.py"""
import os
import random
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import backtest_sync as bt  # noqa: E402
import cross_sync as cs  # noqa: E402


def bdays(n, start=date(2025, 1, 1)):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def walk(rng, D, v, step, lo):
    out = []
    for d in D:
        v = max(lo, v + rng.gauss(0, step))
        out.append([d, v])
    return out


def market(seed, n=260):
    rng, D = random.Random(seed), bdays(n)
    S = {"y2": walk(rng, D, 4, .05, .1), "y10": walk(rng, D, 4.3, .05, .1), "move": walk(rng, D, 90, 4, 40),
         "credit": {"整體 HY": walk(rng, D, 3.5, .07, 2)}, "sofr_iorb": walk(rng, D, 0, .02, -.1),
         "sofr99_iorb": walk(rng, D, .08, .03, -.1), "srf": [[d, 0.0] for d in D],
         "dxy": walk(rng, D, 100, .5, 80), "usdjpy": walk(rng, D, 150, 1.2, 100)}
    return D, S


def prod(D, S):
    return cs.evaluate_sync(D, S["y2"], S["y10"], S["move"], S["credit"], S["sofr_iorb"], S["sofr99_iorb"],
                            S["srf"], S["dxy"], S["usdjpy"])


def test_lights_match_evaluate_sync():
    seen = set()
    for seed in range(4):
        D, S = market(seed)
        ns = bt.counts(bt.domain_flags(D, S, cs.SYNC_RULES))
        lt = bt.lights(ns, cs.SYNC_RULES)
        for i in range(130, len(D), 3):
            r = prod(D[:i + 1], S)
            assert (r["n"], r["light"]) == (ns[i], lt[i]), D[i]
            seen.add(lt[i])
    assert seen == {"none", "info", "yellow", "red"}


def test_flags_do_not_look_ahead():
    D, S = market(1)
    i = 200
    cut = {k: ({n: s[:i + 1] for n, s in v.items()} if isinstance(v, dict) else v[:i + 1]) for k, v in S.items()}
    a, b = bt.domain_flags([D[i]], S, cs.SYNC_RULES), bt.domain_flags([D[i]], cut, cs.SYNC_RULES)
    assert a == b


def test_live_light_matches_production_with_late_series():
    # 當晚：ICE 利差、SOFR、10Y 缺最後一筆（沿用前一日），evaluate_sync 的結果要與 lights(today=...) 相同
    D, S = market(2)
    R = cs.SYNC_RULES
    lt = bt.lights(bt.counts(bt.domain_flags(D, S, R)), R, today=bt.counts(bt.live_flags(D, S, R)))
    for i in range(130, len(D), 5):
        T = dict(S, y10=S["y10"][:i], sofr_iorb=S["sofr_iorb"][:i], sofr99_iorb=S["sofr99_iorb"][:i],
                 credit={k: v[:i] for k, v in S["credit"].items()})
        assert prod(D[:i + 1], T)["light"] == lt[i], D[i]


def test_forward_starts_next_day():
    D = bdays(6)
    spx = [[d, v] for d, v in zip(D, [100, 50, 45, 60, 55, 70])]
    f = bt.forward(D, spx, 2)
    assert round(f[0][0], 6) == 20 and round(f[0][1], 6) == -10   # 從第 2 天的 50 起算，不含當天 100→50
    assert f[4] is None and f[5] is None


def test_episodes_merge_short_gaps():
    on = [1, 1, 0, 0, 1] + [0] * 6 + [1]
    assert bt.episodes(on) == [(0, 4), (11, 11)]


def test_drawdown_events_and_recall():
    D = bdays(8)
    spx = [[d, v] for d, v in zip(D, [100, 110, 104, 100, 95, 99, 104, 120])]
    ev = bt.drawdown_events(spx, 7)
    assert [(e[0], e[1], e[2]) for e in ev] == [(D[1], D[3], D[4])]
    assert bt.recall(ev, D, [0, 0, 1, 0, 0, 0, 0, 0])[0]["first"] == D[2]
    late = bt.recall(ev, D, [0, 0, 0, 0, 1, 0, 0, 0])[0]
    assert late["first"] is None and late["late"] == D[4]


def test_grid_params_exist_and_report_renders():
    assert set(bt.GRID) <= set(cs.SYNC_RULES)
    D, S = market(3)
    spx = walk(random.Random(9), D, 5000, 60, 1000)
    res, rows = bt.run_sample("測試", D, S, spx, 20, 5, 7)
    md = bt.report([res], 20, 5, 7, [], ["說明"])
    assert len(rows) == len(D) and md.count("**現行**") == len(bt.GRID)
