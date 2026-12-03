"""자동 저장 판단: 직원은 이름만으로 이어도 자동, 고객은 사람이 확인"""
from app.ingest import linking


def ok(basis, role, cand_role):
    return linking._auto_ok(basis, role, [{"role": cand_role}])


def test_staff_name_only_link_is_auto_but_customer_needs_review():
    assert ok("unique_link", "staff", "staff")
    assert not ok("unique_link", "customer", "customer") and not ok("unique_link", None, "staff")
    assert not ok("unique_link", "staff", "customer") and not ok("unique_link", "staff", None)
    assert not ok("ambiguous", "staff", "staff")                    # 후보가 여럿이면 사람이 확인


def test_staff_field():
    f = linking._STAFF_FIELD
    assert all(f.search(x) for x in ("처리: ", "상담 직원: ", "작성:", "담당자: ")) and not f.search("15:02 ") and not f.search("고객명: ")


def test_rule_added_not_flagged_when_model_agrees(monkeypatch):
    from app.pii import pii_pipeline as p
    t = "번호 공일공 팔사칠칠 일이공구"
    s = {"label": "phone_number", "start": 3, "end": len(t)}

    class D:
        def detect_detailed(self, text):
            return {"spans": [], "rules": [], "model": [], "probs": [(3, len(t), True, {"phone_number": self.p})]}
    d = D()
    monkeypatch.setattr(p, "_get_detector", lambda: d)
    monkeypatch.setattr(p, "complete_spans", lambda text, raw: [dict(s)])
    d.p = 0.95
    assert p.detect_scored(t)["needs_review"] is False
    d.p = 0.5
    assert p.detect_scored(t)["spans"][0]["flag"] == "rule_added"
