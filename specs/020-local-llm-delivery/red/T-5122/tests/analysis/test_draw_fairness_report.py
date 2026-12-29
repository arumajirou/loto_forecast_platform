"""T-5122 (issue 492): fairness report wording and number recommendation."""

from __future__ import annotations

from loto.analysis.draw_fairness_report import build_fairness_report

FAIR = {"chi_square": 0.9, "pair_max_gap": 0.4, "overlap": 0.2}
SUSPICIOUS = {"chi_square": 0.001, "pair_max_gap": 0.02, "overlap": 0.9}


def test_report_never_claims_fairness_proved() -> None:
    fair = build_fairness_report(FAIR)
    wording = fair["wording"]
    assert isinstance(wording, str)
    assert "この大きさ以上の偏りは見つからなかった" in wording
    assert "証明" not in wording
    assert "公正と証明した" not in wording
    suspicious_wording = build_fairness_report(SUSPICIOUS)["wording"]
    assert "証明" not in suspicious_wording
    assert "見つからなかった" in suspicious_wording


def test_significant_result_gives_no_number_recommendation() -> None:
    report = build_fairness_report(SUSPICIOUS)
    assert report["recommendation"] is None
    assert report["significant"] == ["chi_square", "pair_max_gap"]
    assert "推奨" not in report["wording"]
    assert build_fairness_report(FAIR)["recommendation"] is None
