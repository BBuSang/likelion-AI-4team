"""대화: 질의 가명처리 → 검색 → LLM 답변 (마스킹 텍스트만 전달) → 출력 검사 → 토큰 그대로 표시.

    python -m app.rag.chat "윤선영 고객 대출 상담 내역 알려줘"
    python -m app.rag.chat "보이스피싱 피해 접수 기록"   # 기본 gpt-6-luna

출력 검사 (보여주기 전에)
  1. 토큰 검사: 답변 속 토큰이 LLM 에 준 문서·질의에 실제로 있던 토큰인지 확인.
     LLM 이 바꿔 쓴 토큰(<PERSON_4fefeAAA> 처럼 대소문자 변경)·지어낸 토큰은 [확인 안 된 토큰] 으로 바꿈
     → 나중에 실명 복원할 때 엉뚱한 사람으로 복원되는 것을 막음
  2. 원문 개인정보 검사: 답변을 탐지기에 한 번 더 통과시켜, 토큰이 아닌 원문 개인정보(LLM 이 지어낸 번호 등)가 있으면 가림
     적재 때와 같은 탐지기를 쓰면 LLM 답변의 마크다운·항목 이름('**위임인**')을 이름으로 잡아 정상 답변을 가림
     → 마크다운 기호를 지우고, 이름은 토큰 분류 모델만 쓰는 detect_output() 사용
실명 복원·권한은 종합에서 다룹니다. 이 파일은 vault 에 접근하지 않습니다.
LLM_API_KEY 가 없으면 검색 결과까지만 보여줍니다.
"""
import argparse
import json
import re
import time

import requests

from app.core import access, answer_format, config
from app.pii import pii_pipeline
from .search import search

SYSTEM = (
    "당신은 금융사 사내 문서 검색 도우미입니다. 아래 [문서]의 내용만 근거로 한국어로 간결하게 답하세요.\n"
    "규칙:\n"
    "1. <PERSON_…>, <PHONE_…> 같은 꺾쇠 토큰은 가명처리된 개인정보입니다. 문서에 나온 그대로 한 글자도 바꾸지 말고 "
    "(대소문자 포함) 복사해 쓰세요. 원래 값을 추측하거나 새 토큰을 만들지 마세요.\n"
    "2. 근거 문서는 대괄호로 문서 ID 를 적으세요. [문서]에 있는 ID 만 쓰세요.\n"
    "3. 질문이 '내역·기록·건을 찾아줘'처럼 문서를 찾거나 '~건 있어?', '~건 있으면'처럼 그런 건이 있는지 묻는 것이면, "
    "[문서]에 그런 건이 있을 때 맨 앞 결론에 몇 건이 있고 무슨 일인지 한 문장으로 쓰고, 상세 설명에 관련 문서마다 한 줄씩 "
    "'[문서 ID] 문서 종류 — 핵심 내용(무슨 일, 결과·상태, 날짜)' 형식으로 요약하세요. 번호나 ID 만 나열하지 마세요. "
    "제목 줄의 날짜가 그 문서의 날짜입니다. 날짜·결과가 문서에 없으면 그 부분을 빼고 쓰고, '날짜 미기재'·'결과는 기재되어 있지 않음' 같은 말은 쓰지 마세요"
    "(질문이 날짜·결과를 물었을 때만 예외).\n"
    "4. 질문에 토큰(예: <PERSON_…>)이 있으면, 문서에서 그 토큰과 똑같은 토큰이 나오는 줄·문장을 찾아 "
    "그 줄의 내용(문의·업무 종류, 처리 상태, 특이사항)으로 답하세요. 같은 문서의 다른 사람 이야기는 섞지 마세요.\n"
    "5. 질문과 관련 없는 문서는 빼고, 뺀 문서의 ID 나 뺀 이유는 답변에 아예 쓰지 마세요. "
    "관련 문서가 하나도 없으면 '관련 문서에서 찾을 수 없습니다'라고 답하세요.\n"
    "6. 문서 머리의 (검색 근거: …)는 검색 시스템이 가명처리 전 값으로 확인한 사실입니다. 예를 들어 주소가 "
    "<ADDRESS_…> 로 가려져 있어도 '질문의 지역과 같은 지역의 주소가 있음'이면 그 지역 문서로 보고 답하세요.\n"
    + answer_format.FACT_RULES.format(a=7, b=8, c=9)
    + answer_format.rules("[H0071]처럼 문서 ID", "관련 문서에서 찾을 수 없습니다")
)


def _context(docs):
    """LLM 에 넘길 문서. 검색 근거가 있으면 문서 머리에 붙인다 (질문에 있던 내용만, 새 개인정보 없음)."""
    parts = []
    for d in docs:
        why = f" (검색 근거: {'; '.join(d['reasons'])})" if d.get("reasons") else ""
        day = doc_date(d["masked_text"])
        parts.append(f"[{d['doc_id']}]{f' (문서 날짜: {day})' if day else ''}{why}\n{d['masked_text']}")
    return "\n\n".join(parts)


# ── 한 사람(고객)의 기록 모두 보기 ─────────────────────────────
# 상담원은 고객을 알고 묻는데 근거가 3건뿐이라 이력이 빠지고, 물은 주제만 없어도 '없다'고만 답하던 것 (강사 피드백, 96장)
MAX_CONTEXT_EXTRA = 15   # LLM 에 더 넘기는 문서 수 (그 사람이 나오는 줄만)
EXTRACT_CHARS = 450
MAX_LIST = 20            # 코드가 붙이는 기록 목록의 최대 줄 수
# 이력 질문에서 빼고 남는 말이 없으면 '두루 찾는' 질문. 남는 말이 있으면(카드 배송·지점·한도 …) 주제를 콕 집은 질문
_LIST_WORD = re.compile(r"이력|내역|기록|문서|자료|정보|전체|전부|모두|요약|정리|관련|대해|문의|상담|다\s*(?:보여|알려|찾)|뭐|무엇|무슨|어떤|건")
_LIST_FILLER = re.compile(r"<[A-Z_]+_[0-9A-Za-z]+>|" + "|".join(sorted((
    "이력 내역 기록 문서 자료 정보 내용 전부 모두 전체 요약 정리 관련 대해서 대해 관해 문의 상담 요청 고객 직원 담당자 담당 상담원 님 씨 사원 주임 대리 과장 차장 부장 팀장 책임 매니저 보여 알려 찾아 검색 조회 해 줘 주세요 줄래 있어 있나 있는지 있으면 했 "
    "했어 했던 지 뭐 무엇 무슨 어떤 건 것 거 들 다 좀 혹시 예전 지난 최근 이전 과거 그동안 지금까지 일 수 전화 왔는데 지금 맡은 처리한 담당한 다른").split(), key=len, reverse=True))  # 긴 말부터 ('지난' 이 '지' 로 먼저 잘리지 않게)
    + r"|[을를이가은는의에서도만과와로으요야니까어나]|[^가-힣A-Za-z0-9]")
_DATE = re.compile(r"20\d\d[-./년]\s?\d{1,2}[-./월]\s?\d{1,2}일?")
_DOC_DATE = re.compile(r"(?:날짜|신청일자?|작성일자?|접수일자?|기안일자?|등록일자?|발송일자?|처리일자?|상담일자?|일시|일자|작성)\s*[:：]\s*(20\d\d[-./년]\s?\d{1,2}[-./월]\s?\d{1,2}일?)")


def list_intent(masked_q, docs):
    """그 사람의 기록을 두루 찾는 질문인가 (이름만 · 이력 · 요약 · 다 보여줘). 문서 종류를 콕 집은 질문은 아님"""
    from app.agents.router import name_only
    q = masked_q.split("\n(참고:")[0].strip()
    if name_only(q):
        return True
    return bool(_LIST_WORD.search(q)) and not any(d.get("type_hit") for d in docs) and not _LIST_FILLER.sub("", q)


def doc_texts(doc_ids):
    """문서 전체 글 (조각을 이어 붙임). 검색은 문서마다 조각 하나만 돌려주는데, 그 조각엔 제목·날짜·결과가 없을 수 있어
    LLM 이 '날짜 미기재'·'처리 결과 없음'이라고 틀리게 답함 (97장). 검색이 이미 권한으로 거른 문서 ID 만 넘길 것"""
    from app.core import db
    out = {}
    try:
        with db.rag_conn() as conn:
            for d, t in conn.execute("SELECT doc_id, masked_text FROM rag.chunks WHERE doc_id = ANY(%s) ORDER BY doc_id, chunk_idx",
                                     (list(doc_ids),)).fetchall():
                out[d] = f"{out[d]}\n{t}" if d in out else t
    except Exception:  # 못 읽으면 검색이 준 조각 그대로
        return {}
    return out


FULL_CHARS = 1500        # 이보다 짧은 문서는 통째로
MANY_PEOPLE = 6          # 사람이 이보다 많은 목록·일지는 질문의 사람 줄만 (옆 줄의 시각·카드번호를 섞어 읽는 것 방지)


def compose(d, full, people):
    """LLM 에 넘길 문서 글: 짧으면 통째로, 여러 사람의 목록·긴 문서는 제목 + 질문의 사람이 나오는 줄, 사람이 없으면 제목 + 찾은 조각"""
    text = full or d["masked_text"]
    mine = [t for t in people if t in text]
    if mine and (len(text) > FULL_CHARS or len(set(_PERSON_TOKEN.findall(text))) > MANY_PEOPLE):
        return _extract(dict(d, masked_text=text), mine)
    if len(text) <= FULL_CHARS:
        return text
    head = "\n".join(text.split("\n")[:2])
    return d["masked_text"] if d["masked_text"].startswith(head) else f"{head}\n…\n{d['masked_text']}"


def _extract(d, people):
    """문서에서 그 사람이 나오는 줄만 (표면 머리줄도). 짧은 문서는 통째로"""
    text = d["masked_text"]
    if not people or (len(text) <= EXTRACT_CHARS and len(set(_PERSON_TOKEN.findall(text))) <= MANY_PEOPLE):
        return text
    lines = text.split("\n")
    keep = {0}
    for i, ln in enumerate(lines):
        if any(t in ln for t in people):
            keep.add(i)
            if not ln.lstrip().startswith("|") and i + 1 < len(lines) and not _PERSON_TOKEN.search(lines[i + 1]):
                keep.add(i + 1)  # 이어지는 설명 줄. 다른 사람이 나오는 줄은 그 사람 일이므로 안 넣음
            if ln.lstrip().startswith("|"):
                head = i
                while head > 0 and lines[head - 1].lstrip().startswith("|"):
                    head -= 1
                keep.add(head)
    return "\n".join(lines[i] for i in sorted(keep))[:EXTRACT_CHARS * 2]


def doc_date(text):
    """문서 자체의 날짜만 (제목 줄, 또는 작성·접수·일시처럼 날짜 이름이 붙은 것). 본문 속 날짜(해지 요청일·발인 등)는 문서 날짜로 보이면 틀리므로 안 씀"""
    head, _, body = text.partition("\n")
    m = _DATE.search(head) or _DOC_DATE.search(body)
    return (m.group(1) if m.re is _DOC_DATE else m.group()) if m else None


def record_lines(docs, limit=MAX_LIST):
    """기록 목록 (코드가 만듦 — LLM 이 빠뜨리지 않게): [문서 ID] 종류 · 날짜"""
    lines = [f"- [{d['doc_id']}] {d.get('doc_type') or '문서'}{' · ' + dt if (dt := doc_date(d['masked_text'])) else ''}" for d in docs[:limit]]
    return lines + ([f"- 외 {len(docs) - limit}건"] if len(docs) > limit else [])


UNVERIFIED = "[확인 안 된 토큰]"
# 대소문자가 바뀐 토큰까지 잡으려고 검사용은 대소문자 무시
_ANY_TOKEN = re.compile(r"<[A-Za-z_]+_[0-9A-Za-z]+>")
_BRACKET_TOKEN = re.compile(r"\[([A-Z_]+_[0-9a-f]{8})\]")  # LLM 이 꺾쇠를 대괄호로 바꿔 쓴 토큰
_CUT_TOKEN = re.compile(r"(<[A-Z_]+_[0-9a-f]{8})(?![0-9A-Za-z>])")
_MARKDOWN = re.compile(r"[*#`>|]")


def check_output(answer_text, allowed_tokens, safe_words=(), skip_labels=()):
    """보여주기 전 출력 검사. (고친 답변, 검사 결과) 반환.
    safe_words: 개인정보가 아닌 걸 아는 말 (문서 종류 이름). '한도하향통지'를 모델이 이름으로 잡아 가리던 오탐 방지 (19장)
    skip_labels: 이 라벨은 가리지 않음. 공개 자료만 쓴 답은 이름을 안 가림 — 질문의 이름은 공개 RAG 로 가기 전에 지우고
    공개 자료엔 고객 이름이 없어서, 잡히는 건 '후보 조문'의 '조문' 같은 오탐뿐. 번호·이메일 모양은 그대로 검사"""
    answer_text = _CUT_TOKEN.sub(lambda m: m.group(1) + ">", answer_text)  # LLM 이 닫는 꺾쇠를 빠뜨린 토큰('<CARD_dbc48d1a)')
    answer_text = _BRACKET_TOKEN.sub(lambda m: f"<{m.group(1)}>" if f"<{m.group(1)}>" in allowed_tokens else m.group(), answer_text)
    bad = sorted({t for t in _ANY_TOKEN.findall(answer_text) if t not in allowed_tokens})
    fixed = answer_text
    for t in bad:
        fixed = fixed.replace(t, UNVERIFIED)
    # 토큰 자리와 마크다운 기호(** # ` > |)는 같은 길이의 공백으로 바꿔 두고 탐지 (위치는 그대로)
    # — '**신청일**:' 같은 굵은 글씨 머리말이 이름으로 잡히던 오탐의 주원인
    probe = _MARKDOWN.sub(" ", _ANY_TOKEN.sub(lambda m: " " * len(m.group()), fixed))
    for w in safe_words:
        probe = probe.replace(w, " " * len(w))
    # 적재용 detect() 대신 출력용 detect_output() (이름은 모델만 → '위임인'·'인사팀' 같은 오탐 방지)
    spans = [s for s in pii_pipeline.detect_output(probe) if probe[s["start"]:s["end"]].strip() and s["label"] not in skip_labels]
    # 결재 양식의 말('기안', '기안일')을 이름으로 잡아 '<PERSON_…>은 2026.10.04' 로 보이던 오탐 (96장)
    spans = [s for s in spans if s["label"] != "person" or not pii_pipeline.is_form_word(probe[s["start"]:s["end"]])]
    raw = [{"label": s["label"], "text": probe[s["start"]:s["end"]]} for s in spans]
    if spans:
        fixed, _ = pii_pipeline.pseudonymize(fixed, spans)
    return fixed, {"unverified_tokens": bad, "raw_pii": raw}


_BOUNDARY = re.compile(r"\n|(?<=[.?!。])\s")  # 줄 끝, 문장 끝(마침표·물음표 뒤 공백)


class CheckedStream:
    """답변 스트리밍: LLM 이 보내는 글을 문장·줄 단위로 모았다가 출력 검사(check_output)를 거친 조각만 내보냄.
    검사 전 글은 화면으로 나가지 않음 — 토큰(<PERSON_…>)엔 공백·줄바꿈이 없어 조각 경계에서 잘리지 않음.
    마지막 답(done)은 전처럼 전체 글로 다시 검사하고 화면은 그것으로 바꿈 (조각 검사는 먼저 보여 주기용).
    feed(지금까지 받은 원문 전체) · finish(최종 원문)"""

    def __init__(self, emit, allowed, safe=(), skip_labels=(), fix=None):
        self.emit, self.allowed, self.safe, self.skip, self.fix = emit, allowed, safe, skip_labels, fix
        self.raw, self.sent = "", 0

    def feed(self, text):
        self.raw = text
        last = None
        for m in _BOUNDARY.finditer(text, self.sent):
            last = m.end()
        if last:
            self._out(last)

    def finish(self, text=None):
        if text is not None:
            self.raw = text
        if self.sent < len(self.raw):
            self._out(len(self.raw))

    def _out(self, end):
        seg = self.raw[self.sent:end]
        self.sent = end
        if self.fix:
            seg = self.fix(seg)
        if seg.strip():
            seg, _ = check_output(seg, self.allowed, self.safe, self.skip)
        if seg:
            self.emit(seg)


KEEP_MIN = 0.7  # 이 토큰 점수 이상은 남김 = 조건을 다 맞췄거나, 같은 이름의 '누구인지 미확정'(search.UNRESOLVED)


def select_docs(cands, k):
    """LLM 에 넘길 문서 고르기. 상위 k개를 무조건 넘기면 조건과 상관없는 문서(다른 사람 문서)까지 LLM 이 인용함 (인용 정밀도 0.80).
    - 검색 1위는 항상 넘김 (문서 종류·의미 점수로 1위가 된 문서를 토큰 점수만 보고 빼지 않게)
    - 질의 조건을 어느 정도 맞춘 문서가 있으면, 토큰 점수 KEEP_MIN 미만(다른 사람이 확실 0.3, 조건 무관 0)은 뺌
      미확정(0.7)은 같은 사람일 수 있으므로 남김 — 처음 규칙(1점만 남김)은 미확정 쪽 정답 문서를 버렸음"""
    if not cands or not config.SELECT_FULL_MATCH or max(d.get("token_score", 0) for d in cands) < KEEP_MIN:
        return cands[:k]
    return ([cands[0]] + [d for d in cands[1:] if d.get("token_score", 0) >= KEEP_MIN])[:k]


_ROLE_KO = {"customer": "고객", "staff": "직원", "external": "외부"}


def _topic_matched(query, docs):
    """질문이 1위 문서의 종류를 말하는가 ('콜백 요청 기록' ↔ 콜백요청목록, '개인정보열람청구 접수'). 띄어쓰기 무시, 앞 4글자"""
    q = re.sub(r"\s+", "", query or "")
    t = re.sub(r"\s+", "", (docs[0].get("doc_type") or "") if docs else "")
    return len(t) >= 4 and t[:4] in q


def ambiguity(cands, docs, query=None):
    """되물을지 판단 → (되물을 동명이인 목록, 되물을 때 근거 문서).
    질문이 문서 종류(주제)를 분명히 말하고 1위 문서가 그 종류면, 실제로 답에 쓸 문서(docs)에 같은 이름의 다른 사람이
    2명 이상 섞일 때만 되묻는다 — '표태혁 님 콜백 요청 기록'처럼 답할 문서는 한 사람뿐인데 주제와 상관없는 업무일지
    때문에 되묻던 것 (Holdout2 화면에서 발견). 주제 없이 사람만 찾는 질문('남궁하은 고객 문서만')은 예전처럼 후보 전체로 —
    답에 쓸 문서만 보면 synth2 에서 다른 사람 문서를 인용한 질의가 3개 생김.
    되물을 때는 목록에 나온 문서를 근거 문서로 — 화면 근거 칸·실명 보기가 목록과 같은 문서를 보도록"""
    amb = (cands[0].get("ambiguous_people") if cands else None) or []
    if _topic_matched(query, docs):
        used = {t for d in docs for t in d["tokens"]}
        amb = [a for a in amb if len({t for t, _ in a["candidates"] if t in used}) >= 2]
    listed = {t for a in amb for t, _ in a["candidates"]}
    return amb, ([d for d in cands if listed & set(d["tokens"])] or docs)


def ask_back(amb, cands):
    """동명이인을 고르지 못했을 때 LLM 대신 보여줄 되묻기 답변 (토큰·역할·문서 ID 만, 실명 없음 — 실명 보기로 복원 가능)."""
    lines = []
    for a in amb:
        lines.append(f"질문 속 {a['query_token']} 와 이름이 같은 사람이 문서에 {len(a['candidates'])}명 있어 "
                     "누구인지 정할 수 없습니다.")
        for tok, role in a["candidates"]:
            ids = [f"[{d['doc_id']}] {d['doc_type']}" for d in cands if tok in d["tokens"]]
            lines.append(f"- {tok} ({_ROLE_KO.get(role, '역할 모름')}): {', '.join(ids) or '-'}")
    lines.append("\n어느 분인지 알려 주세요 (고객/직원, 소속 팀, 연락처, 문서 종류 등).")
    return "\n".join(lines)


# 문서 ID: 1·2주차 H0071 · Holdout2 H20139 · 화면 업로드 J35-H20001 (자릿수를 정해 두지 않음 — 화면 pii.ts 와 같은 모양)
DOC_ID = r"[A-Z]\d+[A-Za-z0-9-]*"
_CITE_WORD = re.compile(r"\[\s*문서\s*(" + DOC_ID + r")\s*\]")  # 추론을 끄면 '[문서 T0139]' 로 씀 → '[T0139]' 로 통일
_CITE = re.compile(r"\[" + DOC_ID + r"\]")
_NOT_FOUND = re.compile(r"찾을\s*수\s*없|찾지\s*못했")


def is_not_found(text):
    """LLM 이 '관련 문서에서 찾을 수 없습니다'로 답했는지. 근거 문서를 하나라도 인용했으면 일부라도 답한 것으로 봄"""
    return bool(text) and bool(_NOT_FOUND.search(text)) and not _CITE.search(text)


def _complete(masked_q, context, model, on_delta=None, note=None):
    """LLM 호출. on_delta 를 주면 스트리밍: 글자가 올 때마다 지금까지의 글(검사 전)을 넘긴다 → 화면으로는 CheckedStream 을 거쳐서만.
    note: 질문 뒤에 붙일 안내 (개인정보 없는 고정 문구만)"""
    user_msg = f"[문서]\n{context}\n\n[질문]\n{masked_q}" + (f"\n\n[참고]\n{note}" if note else "")
    payload = {"model": model, **config.sampling_params(model, effort=config.ANSWER_REASONING_EFFORT),
               "messages": [{"role": "system", "content": SYSTEM},
                            {"role": "user", "content": user_msg}]}
    if config.LLM_REASONING_EFFORT and model == "HCX-007":
        payload["reasoning_effort"] = config.LLM_REASONING_EFFORT
    r = requests.post(config.LLM_API_BASE.rstrip("/") + "/chat/completions",
                      headers={"Authorization": f"Bearer {config.LLM_API_KEY}"},
                      json={**payload, "stream": on_delta is not None}, timeout=120, stream=on_delta is not None)
    r.raise_for_status()
    if on_delta is None:
        return r.json()["choices"][0]["message"]["content"]
    text = ""
    for line in r.iter_lines():
        if not line.startswith(b"data:") or line[5:].strip() == b"[DONE]":
            continue
        choices = json.loads(line[5:]).get("choices") or [{}]
        piece = (choices[0].get("delta") or {}).get("content")
        if piece:
            text += piece
            on_delta(text)
    return text


def gather(query, k, user, pinned=None, **kw):
    """사내 근거 모으기 (사내만 답하는 경로와 사내+공개 종합이 같이 씀). 반환 dict:
    masked_q, q_tokens / cands 동명이인 판단용 상위 후보 / docs 근거 문서(전체 글) / more 그 사람의 나머지 문서 /
    person_docs 그 사람이 나오는 문서 모두 / context LLM 에 넘길 문서(제목 + 그 사람 줄)"""
    masked_q, q_tokens, cands = search(query, k * 2, user=user, pinned=pinned, all_person_docs=config.PERSON_DOCS, **kw)  # pinned: 멀티턴에서 고정된 사람
    all_cands, cands = cands, [d for d in cands if not d.get("extra")]
    docs = select_docs(cands, k)
    person_docs = [d for d in all_cands if d.get("person_hit") and config.PERSON_DOCS]  # 질문의 사람이 나오는 문서 모두 (볼 수 있는 것만)
    more = [d for d in person_docs if d["doc_id"] not in {x["doc_id"] for x in docs}]
    people = set(_PERSON_TOKEN.findall(masked_q))
    full = doc_texts([d["doc_id"] for d in docs + more])
    context = [dict(d, masked_text=compose(d, full.get(d["doc_id"]), people)) for d in docs]
    context += [dict(d, masked_text=_extract(dict(d, masked_text=full.get(d["doc_id"], d["masked_text"])), people)) for d in more[:MAX_CONTEXT_EXTRA]]
    # 화면 근거 문서·기록 목록 날짜도 전체 글로
    docs, more, person_docs = ([dict(d, masked_text=full.get(d["doc_id"], d["masked_text"])) for d in ds] for ds in (docs, more, person_docs))
    return {"masked_q": masked_q, "q_tokens": q_tokens, "cands": cands, "docs": docs, "more": more, "person_docs": person_docs, "context": context}


def cited_ids(text):
    return set(re.findall(r"\[(" + DOC_ID + r")\]", text or ""))


def answer(query, k=3, model=None, mode="hybrid", embed_retries=None, rerank=None, on_delta=None, user=access.SYSTEM,
           note=None, pinned=None):
    """user: 묻는 사람 {emp_id, team, role} — 검색 단계에서 권한 밖 문서를 거름.
    note: 에이전트가 붙이는 안내 (예: 법령 부분은 아직 검색 불가).
    on_delta: 답변 스트리밍 — 출력 검사를 거친 조각(글)을 차례로 받음.
    답변은 토큰 상태 그대로. 실명은 화면에 보여 주기 직전 restore.restore_for(답변, user, 근거 문서) 로."""
    from app.agents import progress  # 스트리밍 단계 알림 (스트리밍이 아니면 아무 일 없음)
    t0 = time.perf_counter()
    progress.step("search", sources=["internal"])
    g = gather(query, k, user, pinned, mode=mode, embed_retries=embed_retries, rerank=rerank)
    masked_q, q_tokens, cands, docs, more, person_docs = (g[x] for x in ("masked_q", "q_tokens", "cands", "docs", "more", "person_docs"))
    progress.done("search", counts={"internal": len(docs)})
    t_search = time.perf_counter() - t0
    listing = bool(person_docs) and list_intent(masked_q, docs)
    if listing and len(person_docs) > 1:
        note = ((note + " ") if note else "") + (f"질문은 한 사람의 기록을 두루 찾는 것입니다. [문서] {len(g['context'])}건 중 그 사람의 기록을 "
                                                 "빠짐없이 한 줄씩 쓰세요.")
    context, g1 = pii_pipeline.guard(_context(g["context"]))  # 적재 때 이미 가렸지만, LLM 로 보내기 직전에 한 번 더
    masked_q, g2 = pii_pipeline.guard(masked_q)
    result = {"masked_query": masked_q, "query_tokens": q_tokens, "docs": docs, "answer": None,
              "raw_answer": None, "check": None, "model": model or config.LLM_MODEL,
              "timing": {"search": t_search}, "guard": g1 + g2, "ask_back": False}
    amb, ask_docs = ambiguity(cands, docs, masked_q)
    if amb and config.ASK_BACK:
        result["answer"], result["ask_back"] = ask_back(amb, cands), True
        result["docs"] = ask_docs
        result["check"] = {"unverified_tokens": [], "raw_pii": []}
        return result
    if not config.LLM_API_KEY:
        return result
    allowed = set(pii_pipeline.TOKEN_PATTERN.findall(context + "\n" + masked_q))
    safe = sorted({d["doc_type"] for d in docs if d.get("doc_type")}, key=len, reverse=True)
    # on_delta: 화면 스트리밍 — 검사한 조각만 받음
    stream = CheckedStream(on_delta, allowed, safe, fix=lambda s: _CITE_WORD.sub(r"[\1]", s)) if on_delta else None
    t1 = time.perf_counter()
    progress.step("answer")
    raw_llm = _complete(masked_q, context, result["model"], stream.feed if stream else None, note)
    if stream:
        stream.finish(raw_llm)
    raw = _CITE_WORD.sub(r"[\1]", raw_llm)
    result["timing"]["llm"] = time.perf_counter() - t1
    progress.step("check")
    t2 = time.perf_counter()
    result["answer"], result["check"] = check_output(raw, allowed, safe)
    result["raw_answer"] = raw
    # 못 찾았으면 권한 범위를 알려 주는 고정 문구로 (권한 밖이라 안 보인 걸 버그로 오해하던 것)
    result["not_found"] = is_not_found(result["answer"])
    cited = cited_ids(result["answer"])
    if person_docs and (result["not_found"] or not cited):
        # 물은 내용은 못 찾았어도 그 사람의 기록은 있음 → '없다'로 끝내지 않고 무엇이 있는지 알려 줌
        head = "질문하신 내용은 기록에서 확인되지 않았습니다." if result["not_found"] else result["answer"].rstrip()
        result["answer"] = "\n".join([f"{head} 이 사람이 나오는 기록은 {len(person_docs)}건 있습니다.", "", answer_format.HEAD_DETAIL]
                                     + record_lines(person_docs))
        result["not_found"], result["docs"] = False, person_docs
    elif result["not_found"] and not user.get("system"):
        result["answer"] = access.not_found_text(user)
    elif listing:
        left = [d for d in person_docs if d["doc_id"] not in cited]
        if left:
            result["answer"] = "\n".join([result["answer"].rstrip(), "", f"### 그 밖에 이 사람이 나오는 기록 {len(left)}건"] + record_lines(left))
        result["docs"] = docs + more
    else:
        result["docs"] = docs + [d for d in more if d["doc_id"] in cited]
    result["timing"]["check"] = time.perf_counter() - t2
    return result


_PERSON_TOKEN = re.compile(r"<PERSON_[0-9a-f]{8}>")


def ambiguous_people(text):
    """답변(과 질문)에 나온 사람 토큰 중 '동명이인 가능'인 것.
    같은 이름 토큰(name_token)을 가진 사람이 DB 에 2명 이상이면 — 확정된 다른 사람이 있거나, 근거가 없어 이름 기준으로 묶인
    '미확정' 토큰이 다른 사람과 같이 있는 경우. 이름이 한 명뿐인 경우는 단서가 없어도 표시하지 않음 (너무 자주 뜨지 않게).
    토큰만 보고 판단 (실명 안 씀). 반환: [토큰]"""
    toks = sorted(set(_PERSON_TOKEN.findall(text or "")))
    if not toks:
        return []
    from app.core import db
    with db.rag_conn() as conn, conn.cursor() as cur:
        cur.execute("""SELECT p.person_token FROM rag.persons p
                       WHERE p.person_token = ANY(%s)
                         AND (SELECT count(*) FROM rag.persons q WHERE q.name_token = p.name_token) > 1""", (toks,))
        return sorted(r[0] for r in cur.fetchall())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("query")
    ap.add_argument("-k", type=int, default=3)
    ap.add_argument("--model")
    a = ap.parse_args()
    res = answer(a.query, a.k, a.model)
    print(f"질의(가명처리): {res['masked_query']}")
    print("참고 문서:", ", ".join(d["doc_id"] for d in res["docs"]))
    print("\n답변:", res["answer"] or "(LLM_API_KEY 없음 — 검색 결과만 표시)")
    if res["check"] and (res["check"]["unverified_tokens"] or res["check"]["raw_pii"]):
        print("\n⚠ 출력 검사:", res["check"])
    print("\n시간:", {k: f"{v:.1f}s" for k, v in res["timing"].items()})


if __name__ == "__main__":
    main()
