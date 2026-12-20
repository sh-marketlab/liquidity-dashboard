"""信用利差分層判讀：python -m pytest tests/test_credit_tiers.py"""
import os
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import credit_tiers as ct  # noqa: E402


def ser(vals):
    out, d = [], date(2025, 12, 1)
    for v in vals:
        while d.weekday() >= 5:
            d += timedelta(days=1)
        out.append([d.isoformat(), v])
        d += timedelta(days=1)
    return out


def flat(v, n=300):
    return [v] * n


def build(ccc, b, bb, bbb, hy=None):
    return {"BAMLH0A3HYC": ser(ccc), "BAMLH0A2HYB": ser(b), "BAMLH0A1HYBB": ser(bb),
            "BAMLC0A4CBBB": ser(bbb), "BAMLH0A0HYM2": ser(hy or flat(3.5))}


def test_week_change_uses_prior_week_median():
    s = ser([4.0] * 20 + [4.21, 4.20, 4.22, 9.99, 4.21] + [4.37] * 5)   # 前一週有一天異常 9.99
    bp, pct, base = ct.week_change(s)
    assert base == 4.21 and bp == 16.0


def test_calm():
    r = ct.evaluate_tiers(build(flat(9.0), flat(4.0), flat(2.2), flat(1.1)))
    assert r["level"] == 0 and r["name"] == "平靜"


def test_bottom_only():
    r = ct.evaluate_tiers(build(flat(9.0, 295) + [10.5] * 5, flat(4.0), flat(2.2), flat(1.1)))
    assert r["level"] == 1 and r["widening"] == ["CCC 以下"]


def test_middle_spread_and_trap():
    # 韓國網友的情境：CCC 持平、B 從 4.21 擴大到 4.45 → CCC−B 差距縮小是假象
    r = ct.evaluate_tiers(build(flat(13.6), flat(4.21, 295) + [4.45] * 5, flat(2.3), flat(1.1)))
    assert r["level"] == 2
    assert any("陷阱" in n for n in r["notes"])


def test_bb_then_bbb():
    r = ct.evaluate_tiers(build(flat(9.0), flat(4.0, 295) + [4.4] * 5, flat(2.2, 295) + [2.5] * 5, flat(1.1)))
    assert r["level"] == 3
    r = ct.evaluate_tiers(build(flat(9.0), flat(4.0), flat(2.2), flat(1.1, 295) + [1.3] * 5))
    assert r["level"] == 4


def test_ccc_high_but_flat_is_bottom_pressure():
    ccc = [8.0 + i * 0.02 for i in range(300)]           # 一路墊高，最後一週持平幅度 < 5%
    r = ct.evaluate_tiers(build(ccc, flat(4.0), flat(2.2), flat(1.1)))
    assert r["level"] == 1 and r["tiers"][0]["pct1y"] >= 80


def test_heat_and_gaps_shape():
    r = ct.evaluate_tiers(build(flat(9.0), flat(4.0), flat(2.2), flat(1.1)))
    assert len(r["heat"]["ccc"]) == 60
    assert [g["id"] for g in r["gaps"]] == ["ccc_b", "b_bb", "bb_bbb"]
