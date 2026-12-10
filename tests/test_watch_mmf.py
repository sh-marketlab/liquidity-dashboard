"""MMF 改讀 us-sector-weekly 週報匯出：python -m pytest tests/test_watch_mmf.py"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import fetch_watch as fw  # noqa: E402

WEEKLY = {"weeks": [
    {"week_ending": "2026-11-11", "total": {"assets": 7980.02}},  # 週報缺零售/機構
    {"week_ending": "2026-11-24", "total": {"assets": 7978.93}, "retail": {"assets": 3111.63}, "inst": {"assets": 4867.31}},
    {"week_ending": "2026-12-02", "total": {"assets": 8075.61}, "retail": {"assets": 3114.98}, "inst": {"assets": 4960.64}},
]}
LOCAL = [
    {"date": "2026-11-04", "total": 8015.74, "retail": 3119.28, "institutional": 4896.46},
    {"date": "2026-11-11", "total": 7980.02, "retail": 3114.88, "institutional": 4865.14},
]


def _setup(tmp_path, monkeypatch, http):
    p = tmp_path / "mmf.json"
    p.write_text(json.dumps(LOCAL), encoding="utf-8")
    monkeypatch.setattr(fw, "MMF_MANUAL", str(p))
    monkeypatch.setattr(fw, "http_get", http)
    return p


def test_merge_weekly_into_local(tmp_path, monkeypatch):
    p = _setup(tmp_path, monkeypatch, lambda *a, **k: json.dumps(WEEKLY))
    rows = fw.mmf_manual()
    assert [r["date"] for r in rows] == ["2026-11-04", "2026-11-11", "2026-11-24", "2026-12-02"]
    assert rows[1]["retail"] == 3114.88          # 週報缺 → 沿用本地
    assert rows[-1] == {"date": "2026-12-02", "total": 8075.61, "retail": 3114.98, "institutional": 4960.64}
    assert json.loads(p.read_text(encoding="utf-8")) == rows   # 寫回，weekly-lab 跟著同步


def test_fallback_to_local(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise OSError("offline")
    _setup(tmp_path, monkeypatch, boom)
    assert [r["date"] for r in fw.mmf_manual()] == ["2026-11-04", "2026-11-11"]


def test_pages_fallback(tmp_path, monkeypatch):
    def http(url, **k):
        if "raw.githubusercontent" in url:
            raise OSError("blocked")
        return json.dumps(WEEKLY)
    _setup(tmp_path, monkeypatch, http)
    assert fw.mmf_manual()[-1]["date"] == "2026-12-02"
