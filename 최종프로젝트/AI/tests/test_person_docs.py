"""한 사람의 기록 모두 보기 (96장): 이력 질문 판단, 한 사람으로 정해졌을 때만, 물은 주제가 없어도 있는 기록을 알려 줌. DB·LLM 없이"""
import pytest

from app.rag import chat
from app.rag import search as s

T, U = "<PERSON_ab12cd34>", "<PERSON_ee12cd34>"
AUD = {"emp_id": None, "team": None, "role": "AUDITOR"}


@pytest.mark.parametrize("q", [T, f"{T} 고객", f"{T} 고객 상담 이력 알려줘", f"{T} 고객 문서 다 보여줘", f"{T}님 지난 이력 좀 보여줄래?",
                               f"{T} 고객 관련 내용 요약해줘", f"{T} 고객이 예전에 뭐 문의했어?"])
def test_list_intent(q):
    assert chat.list_intent(q, [])


@pytest.mark.parametrize("q", [f"{T} 고객 지점에서 처리한 기록 있어?", f"{T} 고객 카드 배송 문의 관련 문서 있으면 보여줘", f"{T} 고객 연락처 바꾼 기록 있어?",
                               f"{T} 담당자 동호회 처리한 거 뭐 있었죠?"])
def test_topic_question_is_not_list(q):
    assert not chat.list_intent(q, [])


def test_one_person_only_when_sure():
    r, u = "resolved", "unresolved"
    assert s._one_person({"a"}, []) == "a"
    assert s._one_person({"a", "b"}, []) is None
    assert s._one_person(set(), [("a", "customer", r), ("b", None, u)]) == "a"
    assert s._one_person(set(), [("a", "customer", r), ("b", "staff", r)]) is None   # 이름이 같은 다른 사람 → 안 모음
    assert s._one_person(set(), [("a", None, u)]) == "a" and s._one_person(set(), [("a", None, u), ("b", None, u)]) is None
    assert s._one_person(set(), []) is None
    assert s._one_person(set(), [("a", "staff", r)], "customer") is None and s._one_person(set(), [("a", None, r)], "customer") == "a"


def test_extract_keeps_only_that_person_lines():
    rows = "\n".join(f"| {i} | {U} | 010 | 한도 문의 {i} 길게 길게 길게 길게 길게 |" for i in range(30))
    d = {"masked_text": f"콜백 목록\n| 순번 | 고객명 | 연락처 | 내용 |\n|---|---|---|---|\n{rows}\n| 31 | {T} | 010 | 배송 지연 |"}
    got = chat._extract(d, {T})
    assert "배송 지연" in got and "| 순번 | 고객명" in got and U not in got


def doc(i, hit=True, extra=False, text=None):
    return {"doc_id": f"H{i:04d}", "doc_type": "상담", "masked_text": text or f"{T} 고객 {i}번 일 2026-01-0{i}", "tokens": [T], "score": 1.0,
            "token_score": 1.0, "reasons": [], "ambiguous_people": [], "person_hit": hit, "extra": extra}


def run(monkeypatch, q, reply, docs, user=AUD):
    seen = {}

    def complete(mq, ctx, model, on_delta=None, note=None):
        seen.update(ctx=ctx, note=note)
        return reply
    monkeypatch.setattr(chat, "search", lambda *a, **k: (q, [T], docs))
    monkeypatch.setattr(chat, "_complete", complete)
    monkeypatch.setattr(chat, "doc_texts", lambda ids: {})
    monkeypatch.setattr(chat, "check_output", lambda t, *a, **k: (t, {"unverified_tokens": [], "raw_pii": []}))
    monkeypatch.setattr(chat.config, "LLM_API_KEY", "x")
    monkeypatch.setattr(chat.config, "PERSON_DOCS", True)
    return chat.answer(q, user=user), seen


FIVE = [doc(1), doc(2), doc(3), doc(4, extra=True), doc(5, extra=True)]


def test_history_question_uses_all_records(monkeypatch):
    r, seen = run(monkeypatch, f"{T} 고객 이력 알려줘", "3건입니다. [H0001] [H0002] [H0003]", FIVE)
    assert "[H0005]" in seen["ctx"] and "5건" in seen["note"]
    assert "그 밖에 이 사람이 나오는 기록 2건" in r["answer"] and "[H0004]" in r["answer"]   # LLM 이 빠뜨린 건 코드가 붙임
    assert [d["doc_id"] for d in r["docs"]] == ["H0001", "H0002", "H0003", "H0004", "H0005"]


def test_topic_question_shows_only_top_and_cited(monkeypatch):
    r, seen = run(monkeypatch, f"{T} 고객 카드 배송 건 어떻게 됐어?", "배송됐습니다. [H0004]", FIVE)
    assert seen["note"] is None and "그 밖에" not in r["answer"]
    assert [d["doc_id"] for d in r["docs"]] == ["H0001", "H0002", "H0003", "H0004"]


def test_missing_topic_tells_existing_records(monkeypatch):
    r, _ = run(monkeypatch, f"{T} 고객 골프 회원권 환불 건 있어?", "관련 문서에서 찾을 수 없습니다", FIVE)
    assert r["not_found"] is False and "5건 있습니다" in r["answer"] and "[H0005]" in r["answer"] and len(r["docs"]) == 5


def test_long_list_keeps_title_and_only_that_person(monkeypatch):
    others = "\n".join(f"0{i}:10 <PERSON_0000000{i}> 고객 방문" for i in range(8))
    full = f"[창원지점] 업무 일지 2026-04-18\n{others}\n16:52 {T}님 카드 재발급"
    got = chat.compose(doc(1, text=f"16:52 {T}님 카드 재발급"), full, {T})
    assert got.startswith("[창원지점] 업무 일지 2026-04-18") and "16:52" in got and "05:10" not in got
    short = f"제목\n날짜: 2026-01-05\n{T} 문의\n답변: 수수료 면제"
    assert chat.compose(doc(1, text=f"{T} 문의"), short, {T}) == short          # 짧으면 통째로 (다른 조각의 결과도)
    assert chat.compose(doc(1, text="찾은 조각"), "제목 2026-01-01\n" + "가" * 2000, set()).startswith("제목 2026-01-01")


def test_doc_date_only_document_dates():
    assert chat.doc_date("주간 VOC 요약 (2026-04-27)\n내용") == "2026-04-27"
    assert chat.doc_date("가맹점 정보 변경 요청서\n접수자: 갑 / 접수일: 2026-06-04") == "2026-06-04"
    assert chat.doc_date("분쟁 조정 검토 의견서\n해지 요청이 2026-05-10에 있었던") is None    # 본문 속 날짜는 문서 날짜가 아님
    assert chat.doc_date("[부고]\n발인: 2026.06.24") is None


def test_cut_token_is_closed(monkeypatch):
    monkeypatch.setattr(chat.pii_pipeline, "detect_output", lambda t: [])
    tok = "<CARD_dbc48d1a>"
    assert chat.check_output("기존 카드(<CARD_dbc48d1a)는 정지", {tok})[0] == "기존 카드(<CARD_dbc48d1a>)는 정지"
    assert chat.check_output(f"기존 카드({tok})는 정지", {tok})[0] == f"기존 카드({tok})는 정지"


def test_no_person_still_not_found(monkeypatch):
    r, _ = run(monkeypatch, "영어로 온 메일", "관련 문서에서 찾을 수 없습니다", [doc(1, hit=False)])
    assert r["not_found"] is True


class Cur:
    def __init__(self, known):
        self.known, self.got = known, []

    def execute(self, sql, params):
        want = params["t"] if isinstance(params, dict) else params[0]
        self.got = [(t,) for t in want if t in self.known]

    def fetchall(self):
        return self.got


def test_short_names_before_title_are_masked():
    from app.pii import pii_pipeline as p
    p.detect("준비")   # 실전 1 탐지기 경로
    known = {p.name_token("변혁"), p.given_token("영결")}
    got = lambda q: [q[e["start"]:e["end"]] for e in s._extra_query_spans(q, [], Cur(known)) if e["label"] == "person"]  # noqa: E731
    assert got("변혁 고객 문서 다 보여줘") == ["변혁"] and got("영결 고객 기록") == ["영결"] and got("고객 변혁 건만 보여줘") == ["변혁"]
    assert got("변혁") == ["변혁"] and got("변혁 기록 조회") == ["변혁"]
    assert got("영결") == []                                              # 호칭 없는 성 빼고 이름만은 안 잡음
    assert got("신규 고객 혜택") == got("그 고객 연락처") == got("법인 고객 대출") == []


def test_form_words_are_not_masked_in_answer(monkeypatch):
    from app.pii import pii_pipeline as p
    assert p.is_form_word("기안일") and p.is_form_word("기안") and not p.is_form_word("변혁") and not p.is_form_word("김기안")
    monkeypatch.setattr(p, "detect_output", lambda t: [{"label": "person", "start": t.index(w), "end": t.index(w) + len(w)} for w in ("기안일", "홍길동")])
    out, check = chat.check_output("기안일은 2026.10.04, 담당 홍길동", set())
    assert out.startswith("기안일은 2026.10.04") and "홍길동" not in out and [x["text"] for x in check["raw_pii"]] == ["홍길동"]


def test_bracket_token_is_fixed_only_if_known(monkeypatch):
    monkeypatch.setattr(chat.pii_pipeline, "detect_output", lambda t: [])
    assert chat.check_output("연락처 [PHONE_2daf2176]", {"<PHONE_2daf2176>"})[0] == "연락처 <PHONE_2daf2176>"
    assert chat.check_output("연락처 [PHONE_2daf2176]", set())[0] == "연락처 [PHONE_2daf2176]"


def mixed(monkeypatch, reply):
    from app.agents import agent
    g = {"masked_q": f"{T} 고객 민원 이력이랑 처리 기한 법", "q_tokens": [T], "cands": [doc(1)], "docs": [doc(1)], "more": [doc(2), doc(3)],
         "person_docs": [doc(1), doc(2), doc(3)], "context": [doc(1), doc(2), doc(3)]}
    seen = {}
    ev = {"source": "law", "title": "민원 처리법 제1조", "text": "기한 7일", "score": 1.0}

    def run_plan(masked, plan, searchers, k=5):
        rows = searchers["search_internal"](masked, k)
        seen["rows"] = rows
        return {"steps": [{"id": 1, "tool": "search_internal", "query": "q"}, {"id": 2, "tool": "search_law", "query": "q"}],
                "results": {1: rows, 2: [ev]}, "errors": {}, "replan": {"reason": None}, "cost_usd": 0,
                "timing": {"round1": 0, "replan": 0, "round2": 0, "steps": {}}}
    monkeypatch.setattr(chat, "gather", lambda *a, **k: g)
    monkeypatch.setattr(chat, "check_output", lambda t, *a, **k: (t, {}))
    monkeypatch.setattr(agent, "_public_safe_words", lambda e: [])
    monkeypatch.setattr(agent.planner, "make_plan", lambda *a: ({"steps": []}, None))
    monkeypatch.setattr(agent, "run_plan", run_plan)
    monkeypatch.setattr(agent, "_complete", lambda system, msg, on_delta=None: seen.update(msg=msg) or reply)
    route = {"sources": ["internal", "law"], "route": "mixed"}
    return agent._with_public("q", "q", AUD, route, {"cost_usd": 0, "pending": []}, {}, 3), seen


def test_mixed_question_uses_all_records(monkeypatch):
    r, seen = mixed(monkeypatch, "기한은 7일입니다. [H0001] [H0003] [LAW-1]")
    assert "[H0003]" in seen["msg"] and [x["doc_id"] for x in seen["rows"]] == ["H0001"]   # 종합엔 모두, 다시 계획엔 상위 문서만
    assert [d["doc_id"] for d in r["docs"]] == ["H0001", "H0003", "LAW-1"] and "### 이 사람이" not in r["answer"]


def test_mixed_question_without_record_citation_lists_records(monkeypatch):
    r, _ = mixed(monkeypatch, "관련 기록과 자료에서 찾을 수 없습니다")
    assert "이 사람이 나오는 사내 기록 3건" in r["answer"] and [d["doc_id"] for d in r["docs"]][:3] == ["H0001", "H0002", "H0003"]
