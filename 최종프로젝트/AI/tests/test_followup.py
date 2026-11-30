"""멀티턴: 분류의 followup 판단, 다시 쓰기 검사, 토큰 → 원문 되돌리기, 앞 대화 있을 때만 다시 쓰기"""
from app.agents import followup, router

H1 = {"query": "황시온 고객 우편물 반송 처리 어디까지 됐어?",
      "masked_query": "<PERSON_ca80d53c> 고객 우편물 반송 처리 어디까지 됐어?",
      "answer": "<PERSON_ca80d53c> 고객의 우편물은 반송 후 주소 확인 중입니다 [H0071]. 담당 <PERSON_11112222> 대리가 처리했습니다."}


def test_router_followup_flag():
    r = router.validate({"sources": [], "clarify": True, "followup": True, "reason": "x"}, "STAFF")
    assert r["route"] == "clarify" and r["followup"] is True
    r = router.validate({"sources": ["law"], "followup": True}, "STAFF")
    assert r["route"] == "public" and r["followup"] is True
    assert router.validate({"sources": ["internal"]}, "STAFF")["followup"] is False
    assert router.validate(None, "STAFF")["followup"] is False       # 분류 실패 → 다시 쓰기 안 함


def test_recent_keeps_last_turns_only():
    hist = [{"masked_query": f"q{i}", "answer": "a"} for i in range(followup.MAX_TURNS + 5)] + [{"masked_query": "  "}, "x"]
    got = [h["masked_query"] for h in followup.recent(hist)]
    assert len(got) == followup.MAX_TURNS and got[0] == "q5"      # 채팅방 전체 (빈 턴 빼고 최대 MAX_TURNS)
    assert followup.recent(None) == [] and followup.recent([]) == []


def test_rewrite_sends_short_context_and_rejects_made_up_tokens(monkeypatch):
    sent = {}

    def fake(system, user, *a, **k):
        sent["user"] = user
        return {"question": fake.q}, {"cost_usd": 0.0001}
    monkeypatch.setattr(followup.llm, "chat_json", fake)

    fake.q = "<PERSON_ca80d53c> 고객 다른 민원 기록 있어?"
    q, _ = followup.rewrite("그 고객 다른 민원도 있어?", [H1])
    assert q == fake.q
    assert "[1] 질문: <PERSON_ca80d53c> 고객 우편물" in sent["user"] and "[지금 질문] 그 고객 다른 민원도 있어?" in sent["user"]
    assert "황시온" not in sent["user"]                                # 원문은 LLM 에 안 감

    long = {**H1, "answer": "가" * 1000}
    followup.rewrite("그럼?", [long])
    assert "가" * followup.ANSWER_CHARS + "…" in sent["user"] and "가" * (followup.ANSWER_CHARS + 1) not in sent["user"]

    fake.q = "<PERSON_99999999> 고객 민원"                            # 앞 대화에 없는 토큰 → 버림
    q, meta = followup.rewrite("그 고객 민원?", [H1])
    assert q is None and meta["rejected"] == "unknown_token"
    fake.q = ""                                                      # 대상을 못 정함
    assert followup.rewrite("그거?", [H1])[0] is None
    assert followup.rewrite("그거?", [])[0] is None                  # 앞 대화 없으면 LLM 도 안 부름


def test_to_raw_uses_question_pairs_then_vault(monkeypatch):
    import app.rag.search as search
    from app.pii import restore

    def fake_mask(text):
        recs = [{"token": "<PERSON_ca80d53c>", "original": "황시온"}] if "황시온" in text else []
        return text, recs
    monkeypatch.setattr(search, "mask_query", fake_mask)
    monkeypatch.setattr(restore, "lookup", lambda toks: {t: {"display": "김담당", "label": "person", "pid": "P7"}
                                                         for t in toks if t == "<PERSON_11112222>"})
    out, pinned = followup.to_raw("<PERSON_ca80d53c> 고객 건 <PERSON_11112222> 대리가 처리했어? <PERSON_00000000>",
                                  "그 고객 건 담당 대리가 처리했어?", [H1])
    assert out == "황시온 고객 건 김담당 대리가 처리했어? <PERSON_00000000>"   # 모르는 토큰은 그대로
    assert pinned == {"김담당": "<PERSON_11112222>"}   # 앞 답변 속 확정된 사람은 검색에서 그 사람으로 고정


def test_context_is_index_of_whole_chat():
    a = "재발송 처리됐습니다. [H0152]\n\n### 상세 설명\n- 긴 설명"
    turns = [{"masked_query": f"q{i}", "answer": a} for i in range(5)]
    ctx = followup._context("그 직원은?", turns, {"H0152": [("<PERSON_aaaaaaaa>", "고객"), ("<PERSON_bbbbbbbb>", "직원")]})
    lines = ctx.split("\n[")
    assert "[1] 질문: q0" in ctx and "[5] 질문: q4" in ctx and ctx.endswith("[지금 질문] 그 직원은?")
    assert ctx.count("상세 설명") == followup.RECENT_TURNS               # 오래된 턴은 결론만
    assert ctx.count("H0152: <PERSON_aaaaaaaa>(고객), <PERSON_bbbbbbbb>(직원)") == 5 and len(lines) > 5


def test_context_limit_keeps_first_question_and_recent(monkeypatch):
    monkeypatch.setattr(followup, "CONTEXT_CHARS", 1500)
    turns = [{"masked_query": f"질문{i} " + "가" * 30, "answer": f"결론{i} " + "나" * 150} for i in range(30)]
    ctx = followup._context("처음 그거", turns)
    assert len(ctx) < 1700 and "[1] 질문: 질문0 " in ctx and "결론0" not in ctx
    assert "[30] 질문: 질문29" in ctx and "결론29" in ctx and "결론28" in ctx


def test_rewrite_uses_doc_people_of_this_user(monkeypatch):
    got = {}

    def people(ids, user):
        got["ids"], got["user"] = set(ids), user
        return {"H0071": [("<PERSON_22222222>", "직원")]}
    monkeypatch.setattr(followup, "doc_people", people)
    monkeypatch.setattr(followup.llm, "chat_json", lambda *a, **k: ({"question": "<PERSON_22222222> 직원이 맡은 문서"}, {}))
    user = {"emp_id": "E1", "team": "t", "role": "STAFF"}
    assert followup.rewrite("그 직원이 맡은 문서", [H1], user=user)[0] == "<PERSON_22222222> 직원이 맡은 문서"
    assert got == {"ids": {"H0071"}, "user": user}
    assert followup.rewrite("그 직원이 맡은 문서", [H1])[0] is None       # 사용자 없이는 근거 문서 사람을 안 봄 → 모르는 토큰

    def broken(ids, user):
        raise RuntimeError
    monkeypatch.setattr(followup, "doc_people", broken)                 # DB 를 못 읽어도 질문·결론만으로
    monkeypatch.setattr(followup.llm, "chat_json", lambda *a, **k: ({"question": "<PERSON_ca80d53c> 고객 문서"}, {}))
    assert followup.rewrite("그 고객 문서", [H1], user=user)[0] == "<PERSON_ca80d53c> 고객 문서"


def test_to_raw_masks_only_needed_turns(monkeypatch):
    import app.rag.search as search
    calls = []

    def fake_mask(text):
        calls.append(text)
        return text, ([{"token": "<PERSON_ca80d53c>", "original": "황시온"}] if "황시온" in text else [])
    monkeypatch.setattr(search, "mask_query", fake_mask)
    hist = [{"query": "적금 이율", "masked_query": "적금 이율"}, H1,
            {"query": "그 고객 다른 건", "masked_query": "<PERSON_ca80d53c> 고객 다른 건"}] + \
           [{"query": f"법 {i}", "masked_query": f"법 {i}"} for i in range(50)]
    assert followup.to_raw("<PERSON_ca80d53c> 고객 민원", "아까 그 고객 민원", hist)[0] == "황시온 고객 민원"
    assert calls == ["아까 그 고객 민원", H1["query"]]                    # 53턴 중 지금 질문과 이름을 친 턴만


def test_who_question_hides_staff(monkeypatch):
    sent = {}
    monkeypatch.setattr(followup, "doc_people", lambda ids, user: {"H0071": [("<PERSON_ca80d53c>", "고객"), ("<PERSON_33333333>", "직원")]})
    monkeypatch.setattr(followup.llm, "chat_json", lambda s, u, *a, **k: sent.update(u=u) or ({"question": "x"}, {}))
    user = {"emp_id": "E1", "team": "t", "role": "STAFF"}
    followup.rewrite("그 건 처리한 직원이 누구야?", [H1], user=user)
    assert "<PERSON_33333333>" not in sent["u"] and "<PERSON_ca80d53c>(고객)" in sent["u"]
    followup.rewrite("그 직원이 맡은 다른 건은?", [H1], user=user)
    assert "<PERSON_33333333>(직원)" in sent["u"]


def test_staff_other_docs_drops_customer():
    people = {"H1": [("<PERSON_aaaaaaaa>", "고객"), ("<PERSON_bbbbbbbb>", "직원"), ("<PERSON_cccccccc>", "직원")]}
    q0 = "아까 그 고객 분쟁 건 처리한 직원이 맡은 다른 문서도 있어?"
    q = "<PERSON_aaaaaaaa> 고객의 분쟁 건을 처리한 <PERSON_bbbbbbbb>, <PERSON_cccccccc> 직원이 맡은 다른 문서도 있어?"
    assert followup._staff_only(q, q0, people) == "<PERSON_bbbbbbbb>, <PERSON_cccccccc> 직원이 맡은 다른 문서도 있어?"
    ok = "<PERSON_bbbbbbbb> 직원이 맡은 다른 문서도 있어?"
    assert followup._staff_only(ok, q0, people) == ok                       # 이미 직원뿐
    c = "<PERSON_aaaaaaaa> 고객 연락처는?"
    assert followup._staff_only(c, "그 고객 연락처는?", people) == c          # 직원을 묻는 게 아님

