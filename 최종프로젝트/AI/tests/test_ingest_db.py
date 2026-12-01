"""업로드 → 탐지 → 검수 → 사람 잇기 → 저장 전체 흐름 (실제 DB + 실제 탐지기, 임베딩은 local).

로컬 DB(infra/docker-compose)가 떠 있을 때만:
    SAEBOM_IT=1 python -m pytest tests/test_ingest_db.py -q
만든 행은 끝에 지움 (다른 데이터는 건드리지 않음).
"""
import json
import os

import pytest

if os.getenv("SAEBOM_IT") != "1":
    pytest.skip("SAEBOM_IT=1 일 때만 (로컬 DB 필요)", allow_module_level=True)

os.environ["EMBED_PROVIDER"] = "local"  # 외부 API 안 씀
os.environ.setdefault("AI_SERVICE_KEY", "test-service-key")

from fastapi.testclient import TestClient  # noqa: E402

from app.core import config, db  # noqa: E402
from app.main import app  # noqa: E402
from app.pii import pii_pipeline  # noqa: E402

H = {"X-Service-Key": config.AI_SERVICE_KEY}
client = TestClient(app)
NAME = "도하람"
PHONE = "010-9871-2034"


@pytest.fixture(autouse=True)
def _no_auto(monkeypatch):
    """기존 흐름 테스트는 검수 대기를 전제로 함 → 자동 승인(29장)은 끄고, test_auto_approve 에서만 켬"""
    monkeypatch.setattr(config, "AUTO_APPROVE", False)


@pytest.fixture(scope="module")
def created():
    jobs = []
    yield jobs
    with db.vault_conn() as vc, vc.cursor() as cur:
        cur.execute("SELECT doc_id FROM vault.staging_doc WHERE job_id = ANY(%s)", (jobs,))
        doc_ids = [r[0] for r in cur.fetchall()]
        cur.execute("SELECT DISTINCT token, pid FROM vault.person_mentions WHERE doc_id = ANY(%s)", (doc_ids,))
        rows = cur.fetchall()
        pids = list({r[1] for r in rows})
        cur.execute("DELETE FROM vault.person_mentions WHERE doc_id = ANY(%s)", (doc_ids,))
        cur.execute("DELETE FROM vault.person_keys WHERE pid = ANY(%s)", (pids,))
        cur.execute("DELETE FROM vault.ingest_job WHERE id = ANY(%s)", (jobs,))
    with db.rag_conn() as rc, rc.cursor() as cur:
        cur.execute("SELECT DISTINCT unnest(tokens) FROM rag.chunks WHERE doc_id = ANY(%s)", (doc_ids,))
        tokens = [r[0] for r in cur.fetchall()]
        cur.execute("DELETE FROM rag.chunks WHERE doc_id = ANY(%s)", (doc_ids,))
        cur.execute("DELETE FROM rag.documents WHERE doc_id = ANY(%s)", (doc_ids,))
        cur.execute("DELETE FROM rag.persons WHERE pid = ANY(%s)", (pids,))
    with db.vault_conn() as vc, vc.cursor() as cur:
        cur.execute("DELETE FROM vault.token_map WHERE token = ANY(%s)", (tokens,))


def upload(created, source, content):
    r = client.post("/internal/ingest/jobs", headers=H,
                    json={"uploader": "it@saebom.test", "source": source, "content": content, "filename": "t"})
    assert r.status_code == 202, r.text
    job_id = r.json()["job_id"]
    created.append(job_id)
    assert client.get(f"/internal/ingest/jobs/{job_id}", headers=H).json()["status"] == "ready"
    return job_id, client.get(f"/internal/ingest/jobs/{job_id}/docs", headers=H).json()


def open_doc(sid):
    r = client.get(f"/internal/ingest/docs/{sid}", params={"actor": "reviewer@saebom.test"}, headers=H)
    assert r.status_code == 200
    return r.json()


def approve(sid, spans, choices=None):
    return client.post(f"/internal/ingest/docs/{sid}/review", headers=H,
                       json={"actor": "reviewer@saebom.test", "action": "approve", "spans": spans, "choices": choices})


def person_link(result):
    [g] = [g for g in result["links"]]
    return g


def test_requires_service_key():
    assert client.get("/internal/ingest/jobs/1").status_code == 401


def test_flow(created):
    # 1. 첫 문서: 새 사람
    _, [d1] = upload(created, "text", f"고객명: {NAME}\n연락처: {PHONE}\n대출 한도 상담을 요청함.")
    assert d1["status"] == "pending"
    doc = open_doc(d1["id"])
    labels = {s["label"] for s in doc["spans"]}
    assert {"person", "phone_number"} <= labels
    r1 = approve(d1["id"], doc["spans"])
    assert r1.status_code == 200, r1.text
    g1 = person_link(r1.json())
    assert g1["basis"] == "new"

    # 같은 문서 다시 승인 → 409
    assert approve(d1["id"], doc["spans"]).status_code == 409

    # 2. 다른 업로드, 같은 전화번호 → 기존 인물과 이어짐 (같은 pid)
    _, [d2] = upload(created, "text", f"민원인: {NAME} (연락처 {PHONE})\n카드 분실 신고 접수.")
    r2 = approve(d2["id"], open_doc(d2["id"])["spans"]).json()
    g2 = person_link(r2)
    assert g2["basis"] == "anchor_link" and g2["pid"] == g1["pid"]

    # 3. 같은 이름, 다른 전화번호 → 다른 사람
    _, [d3] = upload(created, "text", f"고객명: {NAME}\n연락처: 010-5550-7781\n주소 변경 요청.")
    g3 = person_link(approve(d3["id"], open_doc(d3["id"])["spans"]).json())
    assert g3["basis"] == "new" and g3["pid"] != g1["pid"]

    # 4. 닻 없는 언급, 같은 이름 확정 인물이 2명 → 미확정 + 검수자가 고르면 그 사람
    text4 = f"{NAME} 고객이 지난 상담 결과를 다시 문의함."
    _, [d4] = upload(created, "text", text4)
    doc4 = open_doc(d4["id"])
    [p4] = [g for g in doc4["links"]]
    assert p4["basis"] == "unresolved" and set(p4["candidates"]) == {g1["pid"], g3["pid"]}
    g4 = person_link(approve(d4["id"], doc4["spans"], choices={p4["id"]: g1["pid"]}).json())
    assert g4["basis"] == "chosen_link" and g4["pid"] == g1["pid"]

    # 저장된 청크에는 원문 이름·번호가 없고, 1·2·4 문서는 같은 사람 토큰
    with db.rag_conn() as rc, rc.cursor() as cur:
        cur.execute("SELECT doc_id, masked_text FROM rag.chunks WHERE doc_id = ANY(%s)",
                    ([open_doc(x["id"])["doc_id"] for x in (d1, d2, d3, d4)],))
        chunks = dict(cur.fetchall())
    assert all(NAME not in t and "9871" not in t for t in chunks.values())
    tok = {doc_id: set(pii_pipeline.TOKEN_PATTERN.findall(t)) for doc_id, t in chunks.items()}
    person_tok = [{t for t in v if t.startswith("<PERSON_")} for v in tok.values()]
    assert len(set.union(*person_tok)) == 2  # 사람 2명 (1·2·4 = 한 명, 3 = 다른 한 명)


def test_owner_and_uploader_filter(created):
    """팀장은 본인 업로드만 (막는 건 스프링, 여기는 확인용 값)"""
    job_id, [d] = upload(created, "text", "공지 사항입니다.")
    get = lambda path, **q: client.get("/internal/ingest" + path, params=q, headers=H)  # noqa: E731
    assert get("/owner", job_id=job_id).json() == {"uploader": "it@saebom.test"}
    assert get("/owner", staging_id=d["id"]).json() == {"uploader": "it@saebom.test"}
    assert get("/owner", job_id=-1).status_code == 404 and get("/owner").status_code == 404
    mine = get("/jobs", uploader="it@saebom.test").json()
    assert job_id in [j["id"] for j in mine] and {j["uploader"] for j in mine} == {"it@saebom.test"}
    assert get("/jobs", uploader="nobody@saebom.test").json() == []


def test_reviewer_changes_and_reject(created):
    text = f"상담원 메모: {NAME} 고객 이메일 haram.do@example.com 로 서류 발송.\n비고 없음"
    _, [d] = upload(created, "text", text)
    doc = open_doc(d["id"])
    # 검수자: 이메일 구간을 지우고, '비고'를 주소로 (일부러 틀린 예) 추가 → 개수만 확인
    spans = [s for s in doc["spans"] if s["label"] != "email"]
    s = text.index("비고")
    spans.append({"label": "address", "start": s, "end": s + 2, "text": "비고"})
    r = approve(d["id"], spans).json()
    assert r["added"] == 1 and r["removed"] == 1
    # 위치와 글자가 다르면 400
    _, [d2] = upload(created, "text", text)
    bad = [{"label": "person", "start": 0, "end": 3, "text": "엉뚱함"}]
    assert approve(d2["id"], bad).status_code == 400
    r = client.post(f"/internal/ingest/docs/{d2['id']}/review", headers=H,
                    json={"actor": "reviewer@saebom.test", "action": "reject", "reason": "중복 문서"})
    assert r.json()["status"] == "rejected"
    assert approve(d2["id"], doc["spans"]).status_code == 409


def test_gold_auto_approve(created):
    text = f"송금인: {NAME}\n연락처: {PHONE}\n해외송금 접수."
    gold = pii_pipeline.detect(text)  # 탐지 결과와 같은 정답 → 자동 승인
    wrong = gold[:-1]                 # 하나 빠진 정답 → 검수 대기
    content = "\n".join(json.dumps({"id": i, "text": text, "entities": e}, ensure_ascii=False)
                        for i, e in (("A", gold), ("B", wrong)))
    job_id, docs = upload(created, "jsonl", content)
    st = {x["ext_id"]: (x["status"], x["approved_by"]) for x in docs}
    assert st["A"] == ("stored", "gold") and st["B"] == ("pending", None)
    assert client.get(f"/internal/ingest/jobs/{job_id}", headers=H).json()["auto_approved"] == 1


def test_auto_approve(created, monkeypatch):
    """정답 없는 문서: 검수 신호가 없으면 자동 저장(auto), 있으면 검수 대기 + 표시할 구간·힌트"""
    monkeypatch.setattr(config, "AUTO_APPROVE", True)
    plain = "지점 업무 안내: 다음 주 월요일부터 창구 운영 시간이 오전 9시로 바뀝니다."
    one_char = "상담 메모: 464039625067 신규 정보로 카드 재발급을 요청하셨습니다."  # 보완 규칙만 찾은 번호(모델은 확신 없음) → 검수
    content = "\n".join(json.dumps({"id": i, "text": t, "doc_type": "공지"}, ensure_ascii=False) for i, t in (("P", plain), ("R", one_char)))
    job_id, docs = upload(created, "jsonl", content)
    st = {x["ext_id"]: x for x in docs}
    assert (st["P"]["status"], st["P"]["approved_by"]) == ("stored", "auto")
    assert st["R"]["status"] == "pending" and st["R"]["n_flags"] >= 1
    doc = open_doc(st["R"]["id"])
    assert doc["review"]["needs_review"] and any(f["flag"] == "rule_added" for f in doc["review"]["flags"])
    assert client.get(f"/internal/ingest/jobs/{job_id}", headers=H).json()["auto_approved"] == 1


def reopen(sid):
    return client.post(f"/internal/ingest/docs/{sid}/reopen", headers=H, json={"actor": "reviewer@saebom.test"})


def chunk_count(doc_id):
    with db.rag_conn() as rc, rc.cursor() as cur:
        cur.execute("SELECT count(*) FROM rag.chunks WHERE doc_id = %s", (doc_id,))
        return cur.fetchone()[0]


def test_reopen_stored(created):
    """재검수: 저장된 문서 → 검색에서 빠지고 검수 대기, 원문·마지막 구간은 남음 → 다시 승인하면 다시 저장"""
    text = f"고객명: {NAME}\n연락처: 010-4412-9035\n예금 해지 문의."
    _, [d] = upload(created, "text", text)
    doc = open_doc(d["id"])
    spans = [s for s in doc["spans"] if s["label"] != "phone_number"]   # 검수자가 일부러 하나 뺌
    assert approve(d["id"], spans).status_code == 200
    assert chunk_count(doc["doc_id"]) > 0

    r = reopen(d["id"])
    assert r.status_code == 200, r.text
    assert r.json()["from"] == "stored" and r.json()["removed"]["chunks"] > 0
    assert chunk_count(doc["doc_id"]) == 0                        # 검색에서 빠짐
    again = open_doc(d["id"])
    assert again["status"] == "pending" and again["approved_by"] is None
    assert again["text"] == text                                   # 원문 남음
    assert {(s["label"], s["start"]) for s in again["spans"]} == {(s["label"], s["start"]) for s in spans}  # 마지막 구간
    assert again["review"]["reopened"] == {"from": "stored"}

    assert reopen(d["id"]).status_code == 409                      # 이미 검수 대기
    r2 = approve(d["id"], doc["spans"])                            # 이번엔 전화번호까지 넣어 다시 승인
    assert r2.status_code == 200, r2.text
    assert chunk_count(doc["doc_id"]) > 0
    with db.rag_conn() as rc, rc.cursor() as cur:
        cur.execute("SELECT masked_text FROM rag.chunks WHERE doc_id = %s", (doc["doc_id"],))
        assert all("4412" not in t and NAME not in t for (t,) in cur.fetchall())
    with db.vault_conn() as vc, vc.cursor() as cur:
        cur.execute("SELECT action FROM vault.review_log WHERE staging_doc_id = %s ORDER BY id", (d["id"],))
        actions = [a for (a,) in cur.fetchall()]
    assert actions.count("reopen") == 1 and actions.count("approve") == 2


def test_reopen_rejected_and_auto(created, monkeypatch):
    """반려 문서도 검수 대기로. 자동 저장 문서도 재검수하면 사람 승인 전까지 저장 안 됨"""
    _, [d] = upload(created, "text", f"{NAME} 고객 메모 (중복 아님)")
    client.post(f"/internal/ingest/docs/{d['id']}/review", headers=H,
                json={"actor": "reviewer@saebom.test", "action": "reject", "reason": "실수로 반려"})
    r = reopen(d["id"])
    assert r.status_code == 200 and r.json()["from"] == "rejected" and r.json()["removed"] is None
    assert open_doc(d["id"])["status"] == "pending"

    monkeypatch.setattr(config, "AUTO_APPROVE", True)
    plain = "지점 업무 안내: 다음 주 화요일부터 상담 창구가 2층으로 옮겨집니다."
    job_id, [a] = upload(created, "jsonl", json.dumps({"id": "P2", "text": plain, "doc_type": "공지"}, ensure_ascii=False))
    assert (a["status"], a["approved_by"]) == ("stored", "auto")
    r = reopen(a["id"])
    assert r.status_code == 200, r.text
    assert r.json()["from"] == "stored"
    after = open_doc(a["id"])
    assert after["status"] == "pending" and after["approved_by"] is None   # 자동 저장으로 돌아가지 않음
    assert chunk_count(after["doc_id"]) == 0
    assert client.get(f"/internal/ingest/jobs/{job_id}", headers=H).json()["auto_approved"] == 0


def test_reopen_canceled_job_refused(created):
    """취소한 업로드의 반려 문서는 되살리지 않음"""
    job_id, [d] = upload(created, "text", f"{NAME} 고객 메모 (취소할 업로드)")
    client.post(f"/internal/ingest/docs/{d['id']}/review", headers=H,
                json={"actor": "reviewer@saebom.test", "action": "reject", "reason": "반려"})
    assert client.post(f"/internal/ingest/jobs/{job_id}/cancel", headers=H, json={"actor": "reviewer@saebom.test"}).status_code == 200
    assert reopen(d["id"]).status_code == 409


def test_reopen_missing():
    assert reopen(10**12).status_code == 404
