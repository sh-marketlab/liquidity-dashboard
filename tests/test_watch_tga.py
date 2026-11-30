"""fetch_watch 每日 TGA (財政部 DTS) 測試：python -m pytest tests/test_watch_tga.py"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import fetch_watch as fw  # noqa: E402

# 2026-11-24/25 實際 API 回傳格式 (欄位值皆為字串)
SAMPLE = {"data": [
    {"record_date": "2026-11-24", "account_type": "Treasury General Account (TGA) Opening Balance", "open_today_bal": "898796"},
    {"record_date": "2026-11-24", "account_type": "Total TGA Deposits (Table II)", "open_today_bal": "368494"},
    {"record_date": "2026-11-24", "account_type": "Total TGA Withdrawals (Table II) (-)", "open_today_bal": "308899"},
    {"record_date": "2026-11-24", "account_type": "Treasury General Account (TGA) Closing Balance", "open_today_bal": "958390"},
    {"record_date": "2026-11-25", "account_type": "Treasury General Account (TGA) Opening Balance", "open_today_bal": "958390"},
    {"record_date": "2026-11-25", "account_type": "Total TGA Deposits (Table II)", "open_today_bal": "22637"},
    {"record_date": "2026-11-25", "account_type": "Total TGA Withdrawals (Table II) (-)", "open_today_bal": "57464"},
    {"record_date": "2026-11-25", "account_type": "Treasury General Account (TGA) Closing Balance", "open_today_bal": "923563"},
    {"record_date": "2026-11-25", "account_type": "Short-Term Cash Investments", "open_today_bal": "null"},
]}


def test_tga_daily_parses_closing_balance(monkeypatch):
    seen = {}

    def fake(url, **k):
        seen["url"] = url
        return json.dumps(SAMPLE)
    monkeypatch.setattr(fw, "http_get", fake)
    bal, flow = fw.tga_daily()
    assert bal == [["2026-11-24", 958390.0], ["2026-11-25", 923563.0]]
    assert flow["2026-11-25"] == {"dep": 22637.0, "wd": 57464.0}
    assert "operating_cash_balance" in seen["url"]
    assert fw.chg(bal, 1) == -34827.0   # 開盤 958,390 + 存入 22,637 − 支出 57,464


def test_tga_daily_empty_raises(monkeypatch):
    monkeypatch.setattr(fw, "http_get", lambda *a, **k: json.dumps({"data": []}))
    try:
        fw.tga_daily()
    except ValueError:
        return
    raise AssertionError("應該丟 ValueError")


def test_tga_level():
    r = fw.RULES["tga_chg5d"]
    assert fw.level(50000, r) == "ok"
    assert fw.level(120000, r) == "watch"
    assert fw.level(250000, r) == "alert"
    assert fw.level(-300000, r) == "ok"   # 大減＝放水，不亮燈
