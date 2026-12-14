"""2027 Q1 推演 checkpoint 情境測試：python -m pytest tests/test_q1_checkpoints.py"""
import os
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import q1_checkpoints as q  # noqa: E402


def ser(vals, start=date(2026, 10, 1)):
    """把數值串成 [[日期, 值]]，只排工作日"""
    out, d = [], start
    for v in vals:
        while d.weekday() >= 5:
            d += timedelta(days=1)
        out.append([d.isoformat(), v])
        d += timedelta(days=1)
    return out


def ramp(a, b, n):
    return [a + (b - a) * i / (n - 1) for i in range(n)]


FLOOR = ser([4.00] * 70)
RES_OK = ser([2_930_000] * 70)
RES_LOW = ser([2_750_000] * 70)
HY_CALM = ser([3.77] * 70)


# ---------------- ① 殖利率曲線 ----------------
def test_bear_steepening():
    y2 = ser([4.10] * 55 + ramp(4.10, 4.15, 15))
    y10 = ser([4.25] * 55 + ramp(4.25, 4.45, 15))
    c = q.curve_checkpoint(y2, y10, 4.00, RES_OK, HY_CALM)
    assert c["shape"] == "熊陡" and c["stage"] == 1


def test_bear_flattening_inverted():
    y2 = ser([4.20] * 55 + ramp(4.20, 4.45, 15))
    y10 = ser([4.30] * 55 + ramp(4.30, 4.35, 15))
    c = q.curve_checkpoint(y2, y10, 4.00, RES_OK, HY_CALM)
    assert c["shape"] == "熊平倒掛" and c["stage"] == 1


def test_spike_needs_stress():
    y2 = ser([4.10] * 55 + ramp(4.10, 4.45, 15))
    y10 = ser([4.25] * 55 + ramp(4.25, 4.65, 15))
    assert q.curve_checkpoint(y2, y10, 4.00, RES_OK, HY_CALM)["stage"] == 1      # 沒壓力：只算熊陡
    c = q.curve_checkpoint(y2, y10, 4.00, RES_LOW, HY_CALM)                       # 準備金 < 2.8 兆
    assert c["shape"] == "全線急彈" and c["stage"] == 2


def test_bull_steepening_confirmed():
    y2 = ser([4.15] * 62 + ramp(4.15, 3.75, 8))   # 單週急跌
    y10 = ser([4.30] * 62 + ramp(4.30, 4.20, 8))
    c = q.curve_checkpoint(y2, y10, 4.00, RES_OK, HY_CALM)
    assert c["shape"] == "牛陡" and c["stage"] == 3


def test_bull_steepening_not_below_floor():
    y2 = ser([4.40] * 55 + ramp(4.40, 4.10, 15))
    y10 = ser([4.50] * 55 + ramp(4.50, 4.45, 15))
    c = q.curve_checkpoint(y2, y10, 4.00, RES_OK, HY_CALM)
    assert c["shape"] == "牛陡" and c["stage"] == 1   # 2Y 還在 4.00 之上，未確認


# ---------------- ② HY × 2Y ----------------
def test_credit_pre_a():
    k = q.credit_checkpoint(HY_CALM, ser([4.10] * 70), 4.00, [], [])
    assert k["stage"] == 0


def test_credit_a():
    hy = ser([3.8] * 50 + ramp(3.8, 4.3, 20))
    k = q.credit_checkpoint(hy, ser([4.20] * 70), 4.00, [], [])
    assert k["stage"] == 1


def test_credit_b():
    hy = ser([3.8] * 50 + ramp(3.8, 5.4, 20))
    y2 = ser([4.20] * 64 + ramp(4.20, 3.85, 6))
    k = q.credit_checkpoint(hy, y2, 4.00, [], [])
    assert k["stage"] == 2
    assert [c["on"] for c in k["checks"] if c["id"] == "B+"] == [True]


def test_credit_c():
    hy = ser([3.8] * 20 + ramp(3.8, 5.5, 20) + ramp(5.5, 4.6, 30))
    y2 = ser([4.2] * 30 + ramp(4.2, 3.6, 20) + [3.55] * 20)
    move = ser([90] * 20 + ramp(90, 140, 20) + ramp(140, 105, 30))
    bill = ser([4.37] * 30 + ramp(4.37, 3.9, 40))
    k = q.credit_checkpoint(hy, y2, 4.00, move, bill)
    assert k["stage"] == 3 and k["c_support"] == 2


# ---------------- ③ 資金切分 ----------------
def test_funding_stages():
    curve1, credit0 = {"stage": 1}, {"stage": 0}
    tga = ser([1_010_000] * 5)
    f = q.funding_checkpoint(curve1, credit0, RES_OK, HY_CALM, tga, "未觸及")
    assert f["stage"] == 1 and f["checks"][0]["on"] is True
    assert q.funding_checkpoint(curve1, credit0, RES_OK, HY_CALM, tga, "談判中")["stage"] == 2
    assert q.funding_checkpoint(curve1, credit0, RES_LOW, HY_CALM, tga, "未觸及")["stage"] == 2
    assert q.funding_checkpoint(curve1, {"stage": 3}, RES_OK, HY_CALM, tga, "已解決")["stage"] == 3
    assert q.funding_checkpoint(curve1, {"stage": 3}, RES_OK, HY_CALM, tga, "談判中")["stage"] == 2


def test_evaluate_with_missing_data():
    r = q.evaluate_q1([], [], [], [], [], [], [], [], None)
    assert r["curve"]["stage"] is None and r["credit"]["stage"] is None
    assert r["funding"]["stage"] == 1
