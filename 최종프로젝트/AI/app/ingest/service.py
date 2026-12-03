"""적재 흐름: 업로드 → 탐지 → 검수 대기 → 승인/반려 → 사람 잇기 → 가명처리 → 청크·임베딩 → 저장.

- 원문은 vault.staging_doc 에만 둔다 (vault_user). 외부 API(임베딩)로는 가명처리 + guard 를 거친 청크만 나간다
- 정답 라벨(gold)이 있는 문서: 탐지 결과 = 정답이면 자동 승인(approved_by='gold'), 다르면 검수 대기
- 정답이 없는 문서: 검수 신호(확신 낮은 모델 구간·보완 규칙 구간·규칙/모델 엇갈린 이름)가 없으면 자동 승인(approved_by='auto'),
  있으면 검수 대기 + 그 구간과 '놓쳤을 수 있는 곳' 힌트를 검수 화면에 표시 (config.AUTO_APPROVE)
- 저장은 한 번에 한 건 (advisory lock). 같은 사람이 동시에 두 번 새로 생기지 않게
- 검수 기록(review_log)에는 값 없이 라벨·위치·개수만
"""
import collections
import difflib
import json
import re
import logging
import threading

from psycopg.types.json import Jsonb

from app.core import config, db
from app.ingest import linking
from app.ingest.ingest import _display, chunk
from app.pii import pii_pipeline
from app.rag.embed import embed
from app.stt import call_pii

logger = logging.getLogger("ingest")

LABELS = ("person", "phone_number", "email", "address", "resident_registration_number", "account_number", "card_number")
MAX_CHARS = 600            # 청크 크기 (2주차와 같음)
MAX_DOC_CHARS = 20000      # 문서 1건 최대 길이
MAX_DOCS = 2000            # 업로드 1번 최대 건수
_STORE_LOCK_KEY = 74_210_501  # pg_advisory_xact_lock 번호 (저장 단계 한 건씩)
_detect_lock = threading.Lock()  # 탐지 모델을 여러 업로드가 동시에 쓰지 않게


class IngestError(ValueError):
    """요청이 잘못됨 (400)"""


class Conflict(Exception):
    """상태가 맞지 않음 (409)"""


# ---------------------------------------------------------------- 입력 읽기
def parse_upload(source, content, doc_type=None, skipped=None):
    """source: jsonl (1·2주차 형식: 한 줄에 {id, text, doc_type, entities, ...}) / text (줄글 1건).
    반환: [{ext_id, text, doc_type, meta, gold}]
    jsonl 에서 text 가 비었거나 공백뿐인 줄은 파일 전체를 거부하지 않고 건너뜀 → skipped 에 {line, id} 로 담음"""
    if source == "text":
        if not content.strip():
            raise IngestError("빈 글")
        docs = [{"ext_id": None, "text": content, "doc_type": doc_type, "meta": {}, "gold": None}]
    elif source == "jsonl":
        docs = []
        for n, line in enumerate(content.splitlines(), 1):
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                raise IngestError(f"{n}번째 줄: JSON 이 아님")
            if not isinstance(r, dict) or not isinstance(r.get("text"), str):
                raise IngestError(f"{n}번째 줄: text 가 없음")
            if not r["text"].strip():   # 빈 문서: 저장할 내용이 없음 → 건너뜀 (한 건 때문에 파일 전체가 막히지 않게)
                if skipped is not None:
                    skipped.append({"line": n, "id": str(r["id"]) if r.get("id") is not None else None})
                continue
            gold = None
            if isinstance(r.get("entities"), list):
                gold = sorted({(e["label"], int(e["start"]), int(e["end"])) for e in r["entities"]
                               if e.get("label") in LABELS}, key=lambda x: (x[1], x[2]))
                gold = [{"label": l, "start": s, "end": e} for l, s, e in gold]
            meta = {k: v for k, v in r.items() if k not in ("id", "text", "doc_type", "entities", "split")}
            docs.append({"ext_id": str(r["id"]) if r.get("id") is not None else None, "text": r["text"],
                         "doc_type": r.get("doc_type") or doc_type, "meta": meta, "gold": gold})
    else:
        raise IngestError(f"모르는 입력 형식: {source}")
    if not docs:
        raise IngestError("빈 문서뿐이라 올릴 문서가 없음" if skipped else "문서가 없음")
    if len(docs) > MAX_DOCS:
        raise IngestError(f"한 번에 {MAX_DOCS}건까지")
    for i, d in enumerate(docs, 1):
        if len(d["text"]) > MAX_DOC_CHARS:
            raise IngestError(f"{i}번째 문서가 {MAX_DOC_CHARS}자를 넘음")
    return docs


# ---------------------------------------------------------------- 구간 확인
def validate_spans(text, spans):
    """검수 화면이 보낸 구간 확인. 위치는 파이썬 글자 단위(코드포인트).
    span 에 text 를 같이 보내면 원문과 같은지도 본다 (화면 UTF-16 위치가 어긋났는지 잡기)."""
    out = []
    for i, s in enumerate(spans):
        try:
            label, start, end = s["label"], int(s["start"]), int(s["end"])
        except (KeyError, TypeError, ValueError):
            raise IngestError(f"{i}번째 구간: label·start·end 필요")
        if label not in LABELS:
            raise IngestError(f"{i}번째 구간: 모르는 라벨 {label}")
        if not 0 <= start < end <= len(text):
            raise IngestError(f"{i}번째 구간: 위치가 본문 밖")
        if "text" in s and s["text"] != text[start:end]:
            raise IngestError(f"{i}번째 구간: 위치와 글자가 맞지 않음 (화면 위치 계산 확인)")
        if not text[start:end].strip():
            raise IngestError(f"{i}번째 구간: 공백만 있음")
        out.append({"label": label, "start": start, "end": end})
    out.sort(key=lambda s: (s["start"], s["end"]))
    for a, b in zip(out, out[1:]):
        if b["start"] < a["end"]:
            raise IngestError(f"구간이 겹침: {a['start']}-{a['end']} / {b['start']}-{b['end']}")
    return out


def _key(s):
    return (s["label"], s["start"], s["end"])


def diff(detected, final):
    """탐지기 결과 대비 검수자가 바꾼 개수. 같은 위치 다른 라벨 = relabeled, 위치가 바뀌면 지움+추가."""
    d, f = {_key(s) for s in detected}, {_key(s) for s in final}
    d_pos = {(s[1], s[2]): s[0] for s in d}
    f_pos = {(s[1], s[2]): s[0] for s in f}
    relabeled = sum(1 for p, lab in f_pos.items() if p in d_pos and d_pos[p] != lab)
    added = sum(1 for p in f_pos if p not in d_pos)
    removed = sum(1 for p in d_pos if p not in f_pos)
    return {"added": added, "removed": removed, "relabeled": relabeled,
            "detail": {"added": sorted([lab, *p] for p, lab in f_pos.items() if p not in d_pos),
                       "removed": sorted([lab, *p] for p, lab in d_pos.items() if p not in f_pos),
                       "relabeled": sorted([d_pos[p], lab, *p] for p, lab in f_pos.items()
                                           if p in d_pos and d_pos[p] != lab)}}


# ---------------------------------------------------------------- 업로드
def create_job(uploader, source, filename, content, doc_type=None, skipped=None):
    """job 만 만들고 id 를 돌려줌. 탐지는 process_job() 이 (서버에서는 백그라운드로).
    skipped(list) 를 주면 건너뛴 빈 문서가 담김"""
    skipped = [] if skipped is None else skipped
    docs = parse_upload(source, content, doc_type, skipped)
    if skipped:
        logger.info("업로드 %s: 빈 문서 %d건 건너뜀 %s", filename, len(skipped), [x["id"] or f"{x['line']}번째 줄" for x in skipped])
    with db.vault_conn() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO vault.ingest_job (uploader, source, filename, total) VALUES (%s,%s,%s,%s) RETURNING id",
                    (uploader, source, filename, len(docs)))
        job_id = cur.fetchone()[0]
    return job_id, docs


# ---------------------------------------------------------------- 문서 종류 자동 판단
AUTO_TYPE_MARGIN = 0.01   # 1위 종류가 2위보다 이만큼도 안 가까우면 '애매' → 사람이 확인


def guess_doc_type(text, spans):
    """올릴 때 종류를 안 정한(자동) 문서의 종류 고르기 → {doc_type, score, second, second_score, uncertain} 또는 None.
    이미 저장된 문서들의 종류별 평균 임베딩 중 가장 가까운 것. 원문은 쓰지 않음 — 탐지한 개인정보는 [라벨] 로 바꾸고
    guard 로 번호·이메일 모양을 한 번 더 가린 글만 임베딩 (임베딩이 외부 API 여도 원문이 안 나감)"""
    masked = text
    for sp in sorted(spans, key=lambda x: x["start"], reverse=True):
        masked = masked[:sp["start"]] + f"[{sp['label']}]" + masked[sp["end"]:]
    masked, _ = pii_pipeline.guard(masked)
    parts = [c for c in chunk(masked, MAX_CHARS) if c.strip()][:3]   # 앞쪽 세 청크 (긴 문서도 빠르게)
    if not parts:
        return None
    import numpy as np
    vecs = np.asarray(embed(parts), dtype=np.float32)
    v = vecs.mean(0)
    v = v / max(float(np.linalg.norm(v)), 1e-9)
    with db.rag_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT doc_type, 1 - (avg(embedding) <=> %s) AS s FROM rag.chunks WHERE doc_type IS NOT NULL "
                    "GROUP BY doc_type ORDER BY s DESC LIMIT 2", (v,))
        rows = cur.fetchall()
    if not rows:
        return None   # 저장된 문서가 아직 없음 → 종류 없이
    (t1, s1), (t2, s2) = rows[0], rows[1] if len(rows) > 1 else (None, None)
    return {"doc_type": t1, "score": round(float(s1), 4), "second": t2,
            "second_score": round(float(s2), 4) if s2 is not None else None,
            "uncertain": s2 is not None and float(s1) - float(s2) < AUTO_TYPE_MARGIN}


def doc_types():
    """올리기 화면 드롭다운용: 저장된 문서 종류와 문서 수 (많은 순)"""
    with db.rag_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT doc_type, count(*) FROM rag.documents WHERE doc_type IS NOT NULL AND doc_type <> '' "
                    "GROUP BY doc_type ORDER BY count(*) DESC, doc_type")
        return [{"doc_type": t, "docs": n} for t, n in cur.fetchall()]


def process_job(job_id, docs):
    """문서마다 탐지 → staging 저장. 정답이 있고 탐지 = 정답이면, 정답이 없고 검수 신호가 없으면 바로 저장(자동 승인)."""
    try:
        auto = []
        with db.vault_conn() as conn, conn.cursor() as cur:
            for seq, d in enumerate(docs, 1):
                with _detect_lock:
                    # 상담 녹음을 받아쓴 글은 통화 규칙(질문 다음 답 등)까지 — 늘 검수로 감
                    scored = (call_pii.detect_scored if d.get("call") else pii_pipeline.detect_scored)(d["text"])
                spans = sorted(scored["spans"], key=lambda s: (s["start"], s["end"]))
                det = [{"label": s["label"], "start": s["start"], "end": s["end"]} for s in spans]
                review = {"needs_review": scored["needs_review"],
                          "flags": [pii_pipeline.review_flag(s) for s in spans if "flag" in s],
                          "hints": scored["hints"]}
                if not d["doc_type"]:   # 종류 자동: 저장된 문서와 비교해 고름. 애매하면 사람이 확인
                    try:
                        g = guess_doc_type(d["text"], det)
                    except Exception:
                        logger.exception("문서 종류 자동 판단 실패 (job %s #%s)", job_id, seq)
                        g = None
                    d["doc_type"] = (g and g["doc_type"]) or d.get("type_fallback")
                    if g:
                        d["meta"] = {**d["meta"], "doc_type_auto": g}
                        if g["uncertain"]:
                            review["needs_review"] = True
                            review["doc_type_check"] = {"pick": g["doc_type"], "second": g["second"]}
                doc_id = f"J{job_id}-{d['ext_id'] or seq}"
                cur.execute(
                    """INSERT INTO vault.staging_doc (job_id, seq, ext_id, doc_id, doc_type, text, meta, detected, gold, review)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                    (job_id, seq, d["ext_id"], doc_id, d["doc_type"], d["text"], Jsonb(d["meta"]), Jsonb(det),
                     Jsonb(d["gold"]) if d["gold"] is not None else None, Jsonb(review)))
                sid = cur.fetchone()[0]
                if d["gold"] is not None:
                    if {_key(s) for s in det} == {_key(s) for s in d["gold"]}:
                        auto.append((sid, "gold"))
                elif config.AUTO_APPROVE and not review["needs_review"]:
                    auto.append((sid, "auto"))
            # 자동 저장할 문서가 있으면 다 저장할 때까지 storing (화면이 이 동안 저장 건수를 계속 새로 읽음)
            cur.execute("UPDATE vault.ingest_job SET status = %s WHERE id = %s", ("storing" if auto else "ready", job_id))
        for sid, by in auto:  # 업로드 순서대로 한 건씩 저장
            try:
                if by == "auto" and _weak_links(sid):
                    continue  # 이름만으로 기존 사람에 이어지거나 누구인지 못 정함 → 사람이 확인 (검수 대기로 남김)
                store(sid, actor=by, action="auto_approve")
            except Exception:
                logger.exception("자동 승인 저장 실패: staging %s", sid)
        if auto:
            with db.vault_conn() as conn, conn.cursor() as cur:
                cur.execute("UPDATE vault.ingest_job SET status = 'ready' WHERE id = %s", (job_id,))
    except Exception as e:
        logger.exception("job %s 처리 실패", job_id)
        with db.vault_conn() as conn, conn.cursor() as cur:
            cur.execute("UPDATE vault.ingest_job SET status = 'failed', error = %s WHERE id = %s",
                        (type(e).__name__, job_id))


def _weak_links(staging_id):
    """자동 승인 직전 사람 잇기 확인. 약한 판단(linking.WEAK)이 있으면 review.flags 에 'link_check' 를 더하고 True.
    저장 직전에 보는 이유: 같은 업로드의 앞 문서가 저장된 뒤의 사람 목록으로 판단해야 해서"""
    with db.vault_conn() as conn, conn.cursor() as cur:
        d = _load(cur, staging_id)
    weak = [g for g in preview_links(staging_id, d["detected"], _doc=d) if g["needs_check"] and not g["auto_ok"]]
    if not weak:
        return False
    review = d["review"] or {}
    review["needs_review"] = True
    review["link_check"] = [{"mentions": g["mentions"], "basis": g["basis"]} for g in weak]
    with db.vault_conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE vault.staging_doc SET review = %s WHERE id = %s", (Jsonb(review), staging_id))
    return True


# ---------------------------------------------------------------- 상담 녹음
MAX_AUDIO_BYTES = 40 * 1024 * 1024   # 8kHz 스테레오 16비트로 약 20분
MAX_AUDIO_SEC = 30 * 60
AUDIO_FORMATS = "wav·mp3·m4a·aac·flac·ogg·opus·webm"
AUDIO_KINDS = {"call": "상담 녹음", "meeting": "회의 녹음"}


def create_audio_job(uploader, filename, data, doc_type=None):
    """녹음 확인(풀리는지, 길이) → job 만 만들고 id. 받아쓰기·탐지는 process_audio_job() 이 (백그라운드).
    녹음 파일은 어디에도 저장하지 않음 — 받아쓴 글만 staging(vault)에 들어감"""
    from app.stt.transcribe import read_audio
    if not data:
        raise IngestError("빈 파일")
    if len(data) > MAX_AUDIO_BYTES:
        raise IngestError(f"녹음 파일은 {MAX_AUDIO_BYTES // 1024 // 1024}MB 까지")
    try:
        chans, rate = read_audio(data, max_sec=MAX_AUDIO_SEC + 1)
    except ValueError as e:
        if str(e) == "too long":
            raise IngestError(f"녹음은 {MAX_AUDIO_SEC // 60}분까지")
        raise IngestError(f"녹음 파일을 읽지 못했습니다 ({AUDIO_FORMATS})")
    except Exception:
        raise IngestError(f"녹음 파일을 읽지 못했습니다 ({AUDIO_FORMATS})")
    sec = len(chans[0]) / rate if rate else 0
    if sec < 1:
        raise IngestError("녹음이 너무 짧음")
    if sec > MAX_AUDIO_SEC:
        raise IngestError(f"녹음은 {MAX_AUDIO_SEC // 60}분까지")
    with db.vault_conn() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO vault.ingest_job (uploader, source, filename, total, status) "
                    "VALUES (%s, 'audio', %s, 1, 'transcribing') RETURNING id", (uploader, filename))
        job_id = cur.fetchone()[0]
    return job_id, {"sec": round(sec, 1), "channels": len(chans)}


def process_audio_job(job_id, data, doc_type=None, kind="call", speakers=None):
    """받아쓰기 (모델 하나를 한 건씩 씀 = 큐) → 글 1건으로 process_job
    kind: 'call' 상담 (스테레오 = 채널로, 모노 = 목소리로 상담원/고객) · 'meeting' 회의 (목소리로 화자1·화자2…)
    speakers: 회의 참석자 수 (모르면 None)"""
    from app.stt import transcribe as T
    try:
        chans, rate = T.read_audio(data)
        turns = T.transcribe((chans, rate), kind=kind, speakers=speakers)
        text = T.to_text(turns)
        if not text.strip():
            raise IngestError("받아쓴 말이 없음")
        if len(text) > MAX_DOC_CHARS:
            raise IngestError("받아쓴 글이 너무 김")
    except Exception as e:
        logger.exception("job %s 받아쓰기 실패", job_id)
        with db.vault_conn() as conn, conn.cursor() as cur:
            cur.execute("UPDATE vault.ingest_job SET status = 'failed', error = %s WHERE id = %s",
                        (str(e) if isinstance(e, IngestError) else type(e).__name__, job_id))
        return
    spk = sorted({t["speaker"] for t in turns if t["speaker"]})
    by_channel = kind == "call" and len(chans) == 2
    meta = {"source": "audio", "kind": kind, "sec": round(len(chans[0]) / rate, 1), "channels": len(chans),
            "speakers": spk, "speaker_by": "channel" if by_channel else ("voice" if spk else None),
            "stt_model": config.STT_MODEL, "turns": len(turns)}
    if not by_channel and spk:
        meta["spk_model"] = config.STT_SPK_MODEL
    with db.vault_conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE vault.ingest_job SET status = 'processing' WHERE id = %s", (job_id,))
    process_job(job_id, [{"ext_id": None, "text": text, "doc_type": doc_type, "type_fallback": AUDIO_KINDS.get(kind, "상담 녹음"), "meta": meta,
                          "gold": None, "call": True}])


# ---------------------------------------------------------------- 조회
def job_summary(job_id):
    with db.vault_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, uploader, source, filename, total, status, created_at FROM vault.ingest_job WHERE id = %s",
                    (job_id,))
        row = cur.fetchone()
        if row is None:
            return None
        cur.execute("SELECT status, count(*) FROM vault.staging_doc WHERE job_id = %s GROUP BY status", (job_id,))
        counts = dict(cur.fetchall())
        cur.execute("SELECT count(*) FROM vault.staging_doc WHERE job_id = %s AND approved_by IN ('gold', 'auto')",
                    (job_id,))
        auto = cur.fetchone()[0]
    keys = ("id", "uploader", "source", "filename", "total", "status", "created_at")
    return dict(zip(keys, row)) | {"counts": counts, "auto_approved": auto}


def owner(job_id=None, staging_id=None):
    """업로드(또는 그 안의 문서)를 올린 사람. 없으면 None — 스프링이 '본인 업로드만' 확인할 때 씀"""
    with db.vault_conn() as conn:
        if staging_id is not None:
            row = conn.execute("SELECT j.uploader FROM vault.staging_doc d JOIN vault.ingest_job j ON j.id = d.job_id "
                               "WHERE d.id = %s", (staging_id,)).fetchone()
        else:
            row = conn.execute("SELECT uploader FROM vault.ingest_job WHERE id = %s", (job_id,)).fetchone()
    return row[0] if row else None


def list_jobs(limit=50, uploader=None):
    """업로드 목록 (최근 순) + 상태별 문서 수. uploader 를 주면 그 사람이 올린 것만"""
    with db.vault_conn() as conn, conn.cursor() as cur:
        cur.execute("""SELECT j.id, j.uploader, j.source, j.filename, j.total, j.status, j.created_at, j.error,
                              count(d.id) FILTER (WHERE d.status = 'pending'),
                              count(d.id) FILTER (WHERE d.status = 'stored'),
                              count(d.id) FILTER (WHERE d.status = 'rejected'),
                              count(d.id) FILTER (WHERE d.status = 'failed')
                       FROM vault.ingest_job j LEFT JOIN vault.staging_doc d ON d.job_id = j.id
                       WHERE %s::text IS NULL OR j.uploader = %s
                       GROUP BY j.id ORDER BY j.id DESC LIMIT %s""", (uploader, uploader, max(1, min(int(limit), 200))))
        keys = ("id", "uploader", "source", "filename", "total", "status", "created_at", "error",
                "pending", "stored", "rejected", "failed")
        return [dict(zip(keys, r)) for r in cur.fetchall()]


def list_docs(job_id):
    with db.vault_conn() as conn, conn.cursor() as cur:
        cur.execute("""SELECT id, seq, ext_id, doc_id, doc_type, status, approved_by, jsonb_array_length(detected),
                              gold IS NOT NULL,
                              COALESCE(jsonb_array_length(review->'flags'), 0)
                              + COALESCE(jsonb_array_length(review->'link_check'), 0),
                              COALESCE(jsonb_array_length(review->'hints'), 0)
                       FROM vault.staging_doc WHERE job_id = %s ORDER BY seq""", (job_id,))
        keys = ("id", "seq", "ext_id", "doc_id", "doc_type", "status", "approved_by", "n_detected", "has_gold",
                "n_flags", "n_hints")
        return [dict(zip(keys, r)) for r in cur.fetchall()]


BUSY_JOB = ("transcribing", "processing", "storing")


def cancel_job(job_id, actor):
    """잘못 올린 업로드 취소 → {job_id, canceled, deleted, delete_failed} 또는 None(없는 업로드).
    - 아직 저장 안 된 문서(검수 대기·저장 실패): status = canceled, 원문·구간을 비움 (행은 기록용으로 남김)
    - 이미 저장된 문서: 문서 지우기(manage.delete_doc)와 같이 검색·보관소에서 지움 (deletion_log 에 남음)
    처리 중(받아쓰기·탐지·자동 저장)에는 백그라운드 작업과 엇갈리므로 막음. 중간에 실패하면 다시 취소하면 남은 것만 지움"""
    from app.ingest import manage
    with db.vault_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT status FROM vault.ingest_job WHERE id = %s FOR UPDATE", (job_id,))
        row = cur.fetchone()
        if row is None:
            return None
        if row[0] in BUSY_JOB:
            raise Conflict("처리가 끝난 뒤에 취소할 수 있어요")
        cur.execute("""UPDATE vault.staging_doc SET status = 'canceled', text = '', detected = '[]', gold = NULL,
                              final_spans = NULL, meta = '{}', review = NULL, error = NULL
                       WHERE job_id = %s AND status IN ('pending', 'failed') RETURNING id""", (job_id,))
        canceled = [sid for (sid,) in cur.fetchall()]
        for sid in canceled:
            cur.execute("INSERT INTO vault.review_log (staging_doc_id, actor, action) VALUES (%s, %s, 'cancel')",
                        (sid, actor))
        cur.execute("UPDATE vault.ingest_job SET status = 'canceled' WHERE id = %s", (job_id,))
        cur.execute("SELECT doc_id FROM vault.staging_doc WHERE job_id = %s AND status = 'stored' ORDER BY seq",
                    (job_id,))
        stored = [d for (d,) in cur.fetchall()]
    deleted, failed = 0, []
    for doc_id in stored:
        try:
            manage.delete_doc(doc_id, actor, f"업로드 #{job_id} 취소")
            deleted += 1
        except Exception:
            logger.exception("업로드 취소 중 문서 지우기 실패: %s", doc_id)
            failed.append(doc_id)
    return {"job_id": job_id, "canceled": len(canceled), "deleted": deleted, "delete_failed": failed}


# ---------------------------------------------------------------- 재검수 (저장·반려된 문서를 검수 대기로 되돌림)
REOPENABLE = ("stored", "rejected")


def reopen_doc(staging_id, actor):
    """저장·반려된 문서 1건 → 검수 대기 (사람이 다시 승인해야만 저장. 자동 승인은 업로드 처리 때만 돌아서 다시 타지 않음)
    - 저장된 문서: 검색·보관소에서 뺌 (manage.unindex — 지우기와 같은 정리, 단 staging 원문·구간은 남김)
    - 마지막 검수 구간(final_spans)을 남겨 검수 화면이 그대로 불러옴. 반려 문서는 탐지 결과부터
    - 다시 저장하면 공개 범위·팀·담당자는 화면 업로드의 처음 값(restricted)으로 돌아감 — 관리자가 정해 둔 값은 다시 정해야 함
    - 저장과 같은 잠금을 잡아 승인 중인 문서와 엇갈리지 않게 함. 검색에서 빼다 실패하면 저장 상태로 남고, 다시 누르면 남은 것만 뺌
    반환: {status, doc_id, from, removed{...}} 또는 None(없는 문서)"""
    from app.ingest import manage
    vconn = db.vault_conn()
    try:
        with vconn.cursor() as vcur:
            vcur.execute("SELECT pg_advisory_xact_lock(%s)", (_STORE_LOCK_KEY,))
            d = _load(vcur, staging_id, for_update=True)
            if d is None:
                return None
            vcur.execute("SELECT status FROM vault.ingest_job WHERE id = %s", (d["job_id"],))
            job_status = vcur.fetchone()[0]
            if job_status in BUSY_JOB:
                raise Conflict("처리가 끝난 뒤에 재검수할 수 있어요")
            if job_status == "canceled":  # 취소한 업로드의 반려 문서를 되살리지 않게
                raise Conflict("취소한 업로드의 문서는 재검수할 수 없어요")
            if d["status"] not in REOPENABLE:
                raise Conflict(f"재검수할 수 없는 상태: {d['status']}")
            removed = manage.unindex(d["doc_id"]) if d["status"] == "stored" else None
            review = (d["review"] or {}) | {"needs_review": True, "reopened": {"from": d["status"]}}
            vcur.execute("""UPDATE vault.staging_doc SET status = 'pending', approved_by = NULL, reviewed_at = NULL,
                                   reject_reason = NULL, error = NULL, review = %s WHERE id = %s""",
                         (Jsonb(review), staging_id))
            vcur.execute("INSERT INTO vault.review_log (staging_doc_id, actor, action, detail) VALUES (%s,%s,'reopen',%s)",
                         (staging_id, actor, Jsonb({"from": d["status"], "was_auto": d["approved_by"] in ("gold", "auto")})))
        vconn.commit()
        return {"status": "pending", "doc_id": d["doc_id"], "from": d["status"], "removed": removed}
    finally:
        vconn.close()


def _load(cur, staging_id, for_update=False):
    cur.execute("SELECT id, job_id, doc_id, doc_type, text, meta, detected, gold, final_spans, status, approved_by, "
                "review FROM vault.staging_doc WHERE id = %s" + (" FOR UPDATE" if for_update else ""), (staging_id,))
    row = cur.fetchone()
    if row is None:
        return None
    keys = ("id", "job_id", "doc_id", "doc_type", "text", "meta", "detected", "gold", "final_spans", "status",
            "approved_by", "review")
    return dict(zip(keys, row))


def get_doc(staging_id, actor):
    """검수 화면용: 원문 + 탐지 구간 + 사람 잇기 미리보기. 원문이 화면으로 가는 유일한 길이라 조회 기록을 남김."""
    with db.vault_conn() as conn, conn.cursor() as cur:
        d = _load(cur, staging_id)
        if d is None:
            return None
        cur.execute("INSERT INTO vault.review_log (staging_doc_id, actor, action) VALUES (%s, %s, 'view')",
                    (staging_id, actor))
    spans = d["final_spans"] or d["detected"]
    d["links"] = preview_links(staging_id, spans, _doc=d) if d["status"] in ("pending", "failed") else []
    d["spans"] = spans
    return d


# ---------------------------------------------------------------- 검수 때 본문 고치기 (받아쓰기 오류·화자 이름 등)
SPEAKER_LINE = re.compile(r"^\[\d{2,}:\d{2}\] ([^:\n]{1,30}): ", re.M)   # 녹음 글 한 줄 '[분:초] 화자: 말'


def speakers_in(text):
    """녹음 글에 나오는 화자 이름 (처음 나온 순서)"""
    return list(dict.fromkeys(m.group(1) for m in SPEAKER_LINE.finditer(text)))


def remap_spans(old, new, spans):
    """본문이 old → new 로 바뀌었을 때 구간 옮기기 → (옮긴 구간, 못 옮긴 수, new 에서 바뀐 곳 [(시작, 끝)])
    바뀌지 않은 부분 안에 통째로 있는 구간만 새 위치로 옮김. 바뀐 곳에 걸친 구간은 버림 (다시 탐지로 채움)"""
    sm = difflib.SequenceMatcher(None, old, new, autojunk=False)
    blocks = sm.get_matching_blocks()
    kept, dropped = [], 0
    for sp in spans:
        for a, b, n in blocks:
            if n and a <= sp["start"] and sp["end"] <= a + n:
                kept.append({**sp, "start": sp["start"] - a + b, "end": sp["end"] - a + b})
                break
        else:
            dropped += 1
    changed = [(j1, j2) for tag, _, _, j1, j2 in sm.get_opcodes() if tag != "equal"]
    return kept, dropped, changed


def edit_text(staging_id, actor, text, spans):
    """검수하는 사람이 본문을 고침 (검수 대기·실패 문서만).
    spans: 화면의 지금 구간 (옛 본문 위치) → 안 바뀐 곳은 옮기고, 바뀐 곳은 다시 탐지한 구간으로 채움.
    결과 구간은 final_spans 에 '임시 저장' (승인 전이라도 다시 열면 그대로). 정답 라벨(gold)은 위치가 안 맞게 되어 지움.
    처음 원문은 meta.text_original 에 한 번만 남김 (vault 안, 감사용)"""
    if not isinstance(text, str) or not text.strip():
        raise IngestError("본문이 비었습니다")
    if len(text) > MAX_DOC_CHARS:
        raise IngestError(f"본문은 {MAX_DOC_CHARS:,}자까지")
    with db.vault_conn() as conn, conn.cursor() as cur:
        d = _load(cur, staging_id, for_update=True)
        if d is None:
            return None
        if d["status"] not in ("pending", "failed"):
            raise Conflict(f"이미 처리됨: {d['status']}")
        old = d["text"]
        cur_spans = validate_spans(old, spans if spans is not None else (d["final_spans"] or d["detected"]))
        if text == old:
            return {"changed": False, "kept": len(cur_spans), "dropped": 0, "added": 0}
        kept, dropped, changed = remap_spans(old, text, cur_spans)
        meta = dict(d["meta"] or {})
        is_audio = meta.get("source") == "audio"
        with _detect_lock:
            scored = (call_pii.detect_scored if is_audio else pii_pipeline.detect_scored)(text)
        # 다시 탐지는 바뀐 곳에서만 씀. 안 바뀐 곳은 탐지·표시·힌트를 예전 것 그대로 옮김
        # (주변 글이 바뀌면 모델이 안 바뀐 문장에서도 다르게 잡아서, 통째로 다시 쓰면 고치지 않은 곳에 오탐이 새로 생김)
        touches = lambda x: any(x["start"] < j2 and j1 < x["end"] or (j1 == j2 and x["start"] <= j1 <= x["end"]) for j1, j2 in changed)
        overlaps = lambda x, ys: any(x["start"] < y["end"] and y["start"] < x["end"] for y in ys)
        by_pos = lambda xs: sorted(xs, key=lambda x: (x["start"], x["end"]))
        fresh = [x for x in scored["spans"] if touches(x)]
        old_review = d["review"] or {}
        det_kept = remap_spans(old, text, d["detected"] or [])[0]
        det = by_pos(det_kept + [{"label": x["label"], "start": x["start"], "end": x["end"]}
                                 for x in fresh if not overlaps(x, det_kept)])
        added = []
        for x in fresh:
            if not overlaps(x, kept + added):
                added.append({"label": x["label"], "start": x["start"], "end": x["end"]})
        final = by_pos(kept + added)
        flags = remap_spans(old, text, old_review.get("flags") or [])[0] + \
            [pii_pipeline.review_flag(x) for x in fresh if "flag" in x]
        hints = remap_spans(old, text, old_review.get("hints") or [])[0] + [h for h in scored["hints"] if touches(h)]
        review = {"needs_review": True, "flags": by_pos(flags), "hints": by_pos(hints), "edited": True}
        if old_review.get("doc_type_check"):
            review["doc_type_check"] = old_review["doc_type_check"]
        meta.setdefault("text_original", old)
        meta["text_edits"] = int(meta.get("text_edits", 0)) + 1
        if is_audio:
            meta["speakers"] = speakers_in(text)
        if d["gold"] is not None:
            meta["gold_dropped"] = True
        cur.execute("""UPDATE vault.staging_doc SET text = %s, detected = %s, final_spans = %s, review = %s, meta = %s,
                       gold = NULL WHERE id = %s""",
                    (text, Jsonb(det), Jsonb(final), Jsonb(review), Jsonb(meta), staging_id))
        detail = {"chars_before": len(old), "chars_after": len(text), "kept": len(kept), "dropped": dropped,
                  "added": len(added)}
        cur.execute("INSERT INTO vault.review_log (staging_doc_id, actor, action, detail) VALUES (%s, %s, 'edit_text', %s)",
                    (staging_id, actor, Jsonb(detail)))
    return {"changed": True, **{k: detail[k] for k in ("kept", "dropped", "added")}}


def preview_links(staging_id, spans, choices=None, _doc=None):
    """지금 구간으로 저장하면 사람이 어떻게 이어지는지 (저장 안 함)."""
    if _doc is None:
        with db.vault_conn() as conn, conn.cursor() as cur:
            _doc = _load(cur, staging_id)
        if _doc is None:
            return None
    spans = validate_spans(_doc["text"], spans)
    with db.rag_conn() as rc, rc.cursor() as rcur, db.vault_conn() as vc, vc.cursor() as vcur:
        _, groups = linking.link(_doc["doc_id"], _doc["text"], spans, rcur, vcur, choices)
    return linking.public_groups(groups)


# ---------------------------------------------------------------- 검수
def review(staging_id, actor, action, spans=None, reason=None, choices=None, doc_type=None):
    if action == "reject":
        with db.vault_conn() as conn, conn.cursor() as cur:
            d = _load(cur, staging_id, for_update=True)
            if d is None:
                return None
            if d["status"] not in ("pending", "failed"):
                raise Conflict(f"이미 처리됨: {d['status']}")
            cur.execute("""UPDATE vault.staging_doc SET status='rejected', approved_by=%s, reviewed_at=now(),
                           reject_reason=%s WHERE id=%s""", (actor, (reason or "")[:500], staging_id))
            cur.execute("INSERT INTO vault.review_log (staging_doc_id, actor, action, detail) VALUES (%s,%s,'reject',%s)",
                        (staging_id, actor, Jsonb({"reason_given": bool(reason)})))
        return {"status": "rejected"}
    if action != "approve":
        raise IngestError("action 은 approve / reject")
    if spans is None:
        raise IngestError("승인하려면 spans 필요")
    if doc_type is not None and doc_type.strip():   # 검수하는 사람이 종류를 고쳤으면 저장 전에 반영
        with db.vault_conn() as conn, conn.cursor() as cur:
            cur.execute("UPDATE vault.staging_doc SET doc_type = %s WHERE id = %s AND status IN ('pending', 'failed')",
                        (doc_type.strip()[:50], staging_id))
    return store(staging_id, actor=actor, action="approve", spans=spans, choices=choices)


def store(staging_id, actor, action, spans=None, choices=None):
    """승인된 1건 저장. spans 가 없으면 탐지 결과(자동 승인)."""
    vconn = db.vault_conn()
    try:
        with vconn.cursor() as vcur:
            vcur.execute("SELECT pg_advisory_xact_lock(%s)", (_STORE_LOCK_KEY,))
            d = _load(vcur, staging_id, for_update=True)
            if d is None:
                return None
            if d["status"] not in ("pending", "failed"):
                raise Conflict(f"이미 처리됨: {d['status']}")
            final = validate_spans(d["text"], spans if spans is not None else d["detected"])
            changes = diff(d["detected"], final)
            try:
                result = _store_doc(d, final, vcur, choices)
            except (IngestError, Conflict):
                raise
            except Exception as e:
                vconn.rollback()
                with vconn.cursor() as c2:
                    c2.execute("UPDATE vault.staging_doc SET status='failed', error=%s WHERE id=%s",
                               (type(e).__name__, staging_id))
                    c2.execute("INSERT INTO vault.review_log (staging_doc_id, actor, action) VALUES (%s,%s,'store_failed')",
                               (staging_id, actor))
                vconn.commit()
                raise
            vcur.execute("""UPDATE vault.staging_doc SET status='stored', final_spans=%s, approved_by=%s,
                            reviewed_at=now(), error=NULL WHERE id=%s""", (Jsonb(final), actor, staging_id))
            vcur.execute("""INSERT INTO vault.review_log (staging_doc_id, actor, action, added, removed, relabeled, detail)
                            VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                         (staging_id, actor, action, changes["added"], changes["removed"], changes["relabeled"],
                          Jsonb(changes["detail"] | {"links": [{"basis": g["basis"], "n": len(g["mentions"])}
                                                               for g in result["links"]]})))
        vconn.commit()
        return {"status": "stored", "doc_id": d["doc_id"], **{k: changes[k] for k in ("added", "removed", "relabeled")},
                "chunks": result["chunks"], "links": result["links"]}
    finally:
        vconn.close()


def _store_doc(d, final, vcur, choices):
    """사람 잇기 → 가명처리 → guard → 청크 → 임베딩 → rag 저장(커밋) → vault 쓰기(호출한 쪽이 커밋).
    rag 를 먼저 커밋하고 vault 가 실패하면 토큰은 있는데 복원 매핑이 없는 상태가 됨 (유출은 아님). 드묾."""
    doc_id, text = d["doc_id"], d["text"]
    with db.rag_conn() as rconn, rconn.cursor() as rcur:
        linked, groups = linking.link(doc_id, text, final, rcur, vcur, choices)
        masked, records = pii_pipeline.pseudonymize(text, linked)
        masked, _ = pii_pipeline.guard(masked)  # 탐지·검수 모두 놓친 번호·이메일 모양 (API·DB 에 원문이 남지 않게)

        mapping, persons, mentions = {}, {}, []
        extra = collections.defaultdict(set)
        group_of = {(m[0], m[1]): g for g in groups for m in g["mentions"]}
        for r in records:
            extra[r["token"]].update(r["search_tokens"])
            m = mapping.setdefault(r["token"], {"label": r["label"], "normalized": r["normalized"],
                                                "originals": collections.Counter(), "pid": None})
            m["originals"][r["original"]] += 1
            if r["label"] == "person":
                g = group_of[(r["start"], r["end"])]
                m["pid"] = g["pid"]
                p = persons.setdefault(r["token"], {"g": g, "mentions": 0})
                p["mentions"] += 1
                mentions.append((doc_id, r["start"], r["end"], r["token"], g["pid"], g["basis"], g["role"]))

        rows = []
        for i, c in enumerate(chunk(masked, MAX_CHARS)):
            body = set(pii_pipeline.TOKEN_PATTERN.findall(c))
            rows.append({"chunk_id": f"{doc_id}#{i}", "doc_id": doc_id, "chunk_idx": i, "doc_type": d["doc_type"],
                         "masked_text": c, "tokens": sorted(body | {x for t in body for x in extra[t]})})
        vecs = embed([r["masked_text"] for r in rows])  # 가명처리 + guard 된 글만 나감

        rcur.executemany(
            """INSERT INTO rag.chunks (chunk_id, doc_id, chunk_idx, doc_type, masked_text, tokens, embedding)
               VALUES (%(chunk_id)s, %(doc_id)s, %(chunk_idx)s, %(doc_type)s, %(masked_text)s, %(tokens)s, %(embedding)s)""",
            [r | {"embedding": v} for r, v in zip(rows, vecs)])
        # 문서 권한 행 (11장). 화면 업로드는 담당자·팀을 아직 안 정해서 가장 엄격하게: restricted (감사만 봄)
        rcur.execute("""INSERT INTO rag.documents (doc_id, doc_type, owner_emp_id, team, visibility, basis)
                        VALUES (%s, %s, NULL, NULL, 'restricted', %s) ON CONFLICT (doc_id) DO NOTHING""",
                     (d["doc_id"], d["doc_type"], Jsonb({"source": "upload", "job_id": d["job_id"]})))
        for tok, p in persons.items():
            g = p["g"]
            rcur.execute(
                """INSERT INTO rag.persons (pid, person_token, name_token, given_token, role, affiliations, status, mentions)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (pid) DO UPDATE SET mentions = rag.persons.mentions + EXCLUDED.mentions,
                       role = COALESCE(rag.persons.role, EXCLUDED.role),
                       affiliations = ARRAY(SELECT DISTINCT unnest(rag.persons.affiliations || EXCLUDED.affiliations))""",
                (g["pid"], tok, pii_pipeline.name_token(g["name"]),
                 pii_pipeline.given_token(pii_pipeline.split_name(g["name"])[1]), g["role"], sorted(g["affs"]),
                 "resolved" if g["key"] else "unresolved", p["mentions"]))
            rcur.executemany("INSERT INTO rag.person_attrs (pid, label, token) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                             [(g["pid"], lab, t) for lab, t in sorted(g["anchors"])])
        rconn.commit()

    vcur.executemany(
        """INSERT INTO vault.token_map (token, label, normalized, originals, pid, display)
           VALUES (%s,%s,%s,%s,%s,%s)
           ON CONFLICT (token) DO UPDATE SET originals =
               ARRAY(SELECT DISTINCT unnest(vault.token_map.originals || EXCLUDED.originals)),
               pid = COALESCE(EXCLUDED.pid, vault.token_map.pid)""",
        [(t, m["label"], m["normalized"], sorted(m["originals"]), m["pid"], _display(m)) for t, m in mapping.items()])
    vcur.executemany(
        """INSERT INTO vault.person_mentions (doc_id, start_pos, end_pos, token, pid, basis, role)
           VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""", mentions)
    vcur.executemany("INSERT INTO vault.person_keys (pid, name, person_key) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                     [(g["pid"], g["name"], g["key"]) for g in groups])
    return {"chunks": len(rows), "links": linking.public_groups(groups)}
