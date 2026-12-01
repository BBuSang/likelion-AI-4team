"""탐지 + 가명처리 모듈.

  - detect()       : 실전 1에서 고른 운영 탐지기(규칙 + atonlee 합집합, app/pii/detector/pii_detector.py, 실전프로젝트1에서 복사)를 그대로 부릅니다.
  - pseudonymize() : 라벨별로 정규화한 값을 HMAC-SHA256 으로 토큰화합니다 (<PERSON_03f0d420>).
                     같은 값이면 문서·질의를 가리지 않고 항상 같은 토큰이 됩니다 (결정적 토큰).
                     이름은 기본적으로 문자열 기준. 적재 때 person_resolve.resolve() 가 구간에 person_key 를 붙이면
                     HMAC("person|이름|key") 로 사람 단위 토큰을 만들어 동명이인을 나눕니다.
  - search_tokens(): 본문에는 넣지 않고 청크의 tokens 배열(검색 필터)에만 넣는 보조 토큰.
                     이름 토큰 <NAME_…>(동명이인 전체), 이름만 토큰 <GIVEN_…>('시우' 질의용), 주소 조각 <ADDRP_…>(일부 주소 질의용).
                     질의 쪽은 vault 없이 이 토큰들을 직접 계산할 수 있습니다.

지켜야 할 약속 (다른 코드가 이 형식에 의존합니다)
  1. detect(text) -> [{"label": str, "start": int, "end": int}, ...]
       - 위치는 원문 기준 [start, end).
  2. pseudonymize(text, spans) -> (masked_text, records)
       - masked_text : 탐지 구간을 토큰으로 바꾼 텍스트
       - records     : [{"label", "start", "end", "original", "normalized", "token"}, ...]
                       start/end 는 '원문' 기준 위치 (토큰 일관성 채점에 사용)
  3. 토큰은 TOKEN_PATTERN 에 맞아야 합니다. (적재 시 청크별 토큰 목록을 이 패턴으로 뽑습니다)
  4. 비밀키는 config.HMAC_KEY (.env) 에서 읽고 코드에 쓰지 않습니다.
"""
import os
import hashlib
import hmac
import re
import sys
import unicodedata
from pathlib import Path

from app.core import config

TOKEN_PATTERN = re.compile(r"<[A-Z_]+_[0-9A-Za-z]+>")
SEARCH_ONLY_PREFIXES = ("NAME", "GIVEN", "ADDRP")  # tokens 배열에만 있고 본문에는 없는 보조 토큰 (복원 대상 아님)

# 실전 1 탐지기 코드 (app/pii/detector 로 복사해 옴. 내부가 평평한 import 라 sys.path 에 넣어 씀)
DETECTOR_DIR = Path(__file__).resolve().parent / "detector"

# ---------------------------------------------------------------- 탐지
_detector = None


def _get_detector():
    """모델 로딩이 오래 걸리므로(첫 실행 1~2분) 처음 부를 때 한 번만 만든다."""
    global _detector
    if _detector is None:
        from app.core.loading import MODEL_LOAD_LOCK  # 임베딩 모델과 동시에 읽지 않게 (동시 import → ImportError)
        with MODEL_LOAD_LOCK:
            if _detector is None:
                if str(DETECTOR_DIR) not in sys.path:
                    sys.path.insert(0, str(DETECTOR_DIR))
                from pii_detector import PIIDetector
                _detector = PIIDetector()
    return _detector


def detect(text):
    return [{k: s[k] for k in ("label", "start", "end")} for s in detect_scored(text)["spans"]]


# ---------------------------------------------------------------- 검수 대상 고르기
# 기준 A (개선용 세트로 고름, 확인 세트 synth_hard_eval 에서 같은 경향):
#   - 모델만 잡은 구간인데 모델 확률(구간 안 토큰 최소) < REVIEW_MODEL_P        → 오류율 59~70% (≥0.99 는 13%)
#   - 보완 규칙(complete_spans)이 더한 구간                                       → 규칙만의 판단
#   - 규칙이 이름으로 잡았는데 같은 자리를 모델은 이름으로 볼 확률 < REVIEW_RULE_NAME_P → 오류율 70~83%
#   이런 구간이 하나라도 있으면 검수, 없으면 자동 승인
# 힌트(검수 화면 표시용, 검수로 보내는 기준은 아님): 모델이 O 로 냈지만 개인정보 확률 ≥ REVIEW_HINT_P 이고
#   어느 구간에도 안 들어간 곳 = 놓쳤을 수 있는 곳. 기준에 넣으면 쉬운 문서도 26% 가 검수로 가서 뺌 (27장)
# 추가 학습한 모델(PII_MODEL_ATONLEE, 31장)은 확률을 높게 내서 0.95~0.99 구간도 24~86% 틀림 → 0.99.
# 개선용 세트에서 추가 학습 + 0.99 가 원래 모델 + 0.9 보다 검수량은 같고 자동 저장분 오류는 적음
REVIEW_MODEL_P = float(os.getenv("REVIEW_MODEL_P") or (0.99 if os.getenv("PII_MODEL_ATONLEE") else 0.9))
REVIEW_RULE_NAME_P = 0.5
REVIEW_HINT_P = 0.1
# 오탐 가능성 높음 (검수 화면에서 따로 묶어 보임 — 탐지 결과는 그대로, 사람이 보고 지움. 2026-11-30)
#   disagree 중 모델 이름 확률 < REVIEW_LIKELY_FP_P 이고 뒤에 호칭·직함이 없는 것 ('배송지', '내선번호' 의 '선번호')
#   개발용(synth_dev·synth_hard_dev·synth2)에서 고르고 확인용 6개 세트에서 한 번 잼: 69곳 중 63곳 오탐, 6곳은 실제 이름
#   ('고객 독고다율 요청으로', '받는 분: 도하린') → 자동으로 지우면 이름이 새므로 표시만 함
REVIEW_LIKELY_FP_P = 0.0005
FLAG_KO = {"low_conf": "모델 확신 낮음", "rule_added": "보완 규칙이 추가", "disagree": "규칙·모델 판단이 다름"}


def _ov(a, b):
    return a["start"] < b["end"] and b["start"] < a["end"]


def detect_scored(text):
    """detect() 와 같은 구간 + 검수 판단. 반환 {spans: [{label,start,end,src,p,flag?}], hints: [{label,start,end,p}],
    needs_review: bool}. src = rule | model | complete, p = 같은 자리를 모델이 그 라벨로 본 확률(토큰 최소, 없으면 None)"""
    d = _get_detector().detect_detailed(text)
    raw = [{"label": e["label"], "start": e["start"], "end": e["end"]} for e in d["spans"]]
    final = complete_spans(text, raw)
    toks = d["probs"]
    spans = []
    for s in final:
        src = ("rule" if any(_ov(s, r) for r in d["rules"]) else "model" if any(_ov(s, m) for m in d["model"])
               else "name_model" if any(_ov(s, m) for m in d.get("extra", [])) else "complete")
        ps = [t[3].get(s["label"], 0.0) for t in toks if t[0] < s["end"] and s["start"] < t[1]]
        p = round(min(ps), 4) if ps else None
        flag = ("low_conf" if src in ("model", "name_model") and (p or 0.0) < REVIEW_MODEL_P  # 보태기 = 원래 모델은 놓친 자리
                else "rule_added" if src == "complete" and (p or 0.0) < REVIEW_MODEL_P  # 모델도 같은 라벨로 확신하면 둘이 같은 판단
                else "disagree" if src == "rule" and s["label"] == "person" and (p or 0.0) < REVIEW_RULE_NAME_P
                else None)
        likely_fp = (flag == "disagree" and (p or 0.0) < REVIEW_LIKELY_FP_P
                     and not _TITLE_AFTER.match(text[s["end"]:s["end"] + 6]))
        spans.append({**s, "src": src, "p": p, **({"flag": flag} if flag else {}), **({"likely_fp": True} if likely_fp else {})})
    hints = []
    for st, en, is_o, by in toks:
        if not is_o or not by:
            continue
        lab, p = max(by.items(), key=lambda x: x[1])
        if p < REVIEW_HINT_P or any(s["start"] < en and st < s["end"] for s in final):
            continue
        if hints and hints[-1]["label"] == lab and st - hints[-1]["end"] <= 1:  # 이어진 토큰은 한 후보로
            hints[-1]["end"], hints[-1]["p"] = en, round(max(hints[-1]["p"], p), 4)
        else:
            hints.append({"label": lab, "start": st, "end": en, "p": round(p, 4)})
    return {"spans": spans, "hints": hints, "needs_review": any("flag" in s for s in spans)}


def review_flag(s):
    """검수 정보(review.flags)에 넣을 한 구간 — 오탐 가능성 높음 표시가 있으면 같이"""
    return {**{k: s[k] for k in ("label", "start", "end", "flag", "p")}, **({"likely_fp": True} if s.get("likely_fp") else {})}


# ---------------------------------------------------------------- 탐지 보완
# 실전 1 탐지기(app/pii/detector)는 그대로 두고, 그 결과에 최종 프로젝트에서 찾은 두 가지를 더한다.
# 적재가 2주차 탐지 캐시를 읽을 때도(load.load) 같은 함수를 지나므로 어디서 탐지하든 결과가 같다.
#  ① 라벨 없는 긴 숫자: guard 가 <MASKED> 로 가리던 9자리 이상 숫자를 번호 토큰으로 → 그 번호로 검색·실명 복원 가능
#     (synth3 '(464039625067 신규 정보…' 같은 계좌 13개). 라벨은 모양으로 고름 — 틀려도 가려지는 건 같음
#     사업자번호·접수번호·사건번호처럼 개인정보가 아닌 번호는 빼고 guard 에 맡김 (실전1 정답 기준)
#  ② 이름 오탐: 법 줄임말('신정법', '금소법' — 에이전트가 사람 기록으로 보냄)과 상태·업무 말('보류', '상태', '이수')
#     — 뒤에 호칭·직함이 붙으면('이수 님') 이름으로 남김
_TITLE_AFTER = re.compile(r"\s?(님|씨|고객|대리|과장|차장|부장|팀장|주임|사원|선임|책임|이사|상무|전무|대표|매니저|프로|원장|지점장)")
# 이름 범위 끝에 띄어 쓴 직급·호칭 (Holdout2 '변혁 사원' → 정규화가 '변혁사원'이 돼 다른 문서의 '변혁'과 안 이어짐)
_TITLE_TAIL = re.compile(r"(?<=[가-힣]{2})\s+(님|씨|고객님?|대리|과장|차장|부장|팀장|주임|사원|선임|책임|이사|상무|전무|대표|매니저|원장|지점장)$")
_LAW_ABBR = re.compile(r"[가-힣]{2}법")  # 세 글자 + '법' 끝 (신정법·금소법·전금법·여전법·개보법·특금법 …)
_NOT_NAME_WORDS = {"보류", "상태", "현 상태", "접수", "완료", "처리", "이수", "이미", "서술형"}
# 업무 말 + 된/될 (반송된·연체된·누락될). 탐지 모델이 뒤의 '고객'을 보고 이름으로 잡음 (UI 질문에서 발견, 25장)
# 정답 라벨 19,162개 이름 중 된/될 로 끝나는 것 0개
_VERB_FORM = re.compile(r"[가-힣]{2}[된될]")
# 이메일 모양: '@' 또는 'at'·'(at)'·'골뱅이'로 바꿔 쓴 것 ('doyoung at example.com', 'sooha.at.example.com') + 도메인 점
_EMAIL_SHAPE = re.compile(r"(@|(?<![A-Za-z])at(?![A-Za-z])|골뱅이).*\.", re.S)
# 개인정보가 아닌 번호 (라벨이 앞에 오거나 모양이 정해진 것) — 이건 guard 가 전처럼 <MASKED> 로만 가림
_ID_LABEL_BEFORE = re.compile(r"(사업자(?:등록)?\s?번호|(?:접수|주문|사건|민원|송장|운송장|예약|회원|계약|문서|관리|승인|거래|신청|"
                              r"요청|티켓|등록|증권|고객|사원|직원)\s?(?:번호|건)|운송장|송장|대표\s?번호|경찰청|내선|사번|REQ|VOC)"
                              r"[^\d\n]{0,8}$")
_ID_LABEL_AFTER = re.compile(r"^\s?(?:\((?:대표|운송장|송장|접수|주문|사업자)|\([^)]{0,8}아님|번\s?참고)")
_ID_PREFIX = re.compile(r"[A-Za-z]{1,5}-$")  # SD-20240715-88, CAN-20240610-22 같은 영문 머리 번호
_ID_SHAPE = re.compile(r"\d{3}-\d{2}-\d{5}|(?:19|20)\d{2}(?:\d{2}){0,2}-\d{3,8}")  # 사업자번호 3-2-5, 날짜로 시작하는 접수번호


# ③ 성 없는 두 글자 이름 + 호칭·직함 ('보람대리님', '다운고객님', '하늘 고객이')
#    실전 1 규칙은 '우수고객님'·'신규 고객' 같은 일반 말 때문에 두 글자 + 고객·직함을 일부러 안 잡음.
#    그 일반 말을 '고객·직원 앞에 오는 꾸밈말' 목록으로 빼고 잡는다. 목록은 데이터에서 뽑지 않고 국어 쓰임으로 만듦
_GIVEN_TITLE = re.compile(
    r"(?:(?<![가-힣])|(?<=회원)|(?<=창구)|(?<=담당))([가-힣]{2})( ?)"
    r"(?=(고객|대리|과장|차장|부장|팀장|주임|선임|책임)(?:님)?"
    r"(?:께서|에게|한테|이랑|이나|께|이|가|은|는|의|과|와|도|을|를|만|나|이고|이며|까지|부터)?(?![가-힣]))")
_TITLE_MODIFIERS = {
    # 범위·지시
    "해당", "기존", "신규", "전체", "모든", "일부", "다수", "소수", "각각", "상기", "위의", "다른", "같은", "이번", "지난",
    "다음", "본인", "우리", "저희", "상대", "대상", "관련", "주요", "핵심", "일반", "특정", "개별", "여러", "어느", "모두",
    # 고객 종류
    "우수", "우량", "우대", "단골", "장기", "휴면", "연체", "고령", "청년", "노인", "성인", "해외", "국내", "외국", "개인",
    "법인", "기업", "가입", "탈퇴", "이탈", "잠재", "불만", "민원", "악성", "거래", "카드", "대출", "예금", "보험", "회원",
    "골드", "실버", "가족", "부모", "자녀", "남성", "여성", "남자", "여자", "직장", "학생", "주부", "사업", "상인", "미납",
    "신청", "피해", "분실", "명의", "실제", "최초", "최근", "과거", "현재", "당일", "익일", "예비", "임시", "정식", "내부",
    # 직원 쪽
    "담당", "직원", "부서", "선배", "후배", "동기", "신입", "경력", "전임", "후임", "현임", "책임", "선임", "본사", "지점",
    "영업", "인사", "총무", "재무", "감사", "심사", "상담", "창구", "콜센", "센터", "본부", "팀의", "부의",
}
_DEPT_END = re.compile(r"[팀부과실국청원]$")


# ⑥ Holdout2 첫 실행에서 찾은 것 (2026-11-26, Holdout2 를 보고 더한 규칙 — 처음 점수와 따로 보고)
#  오탐: 양식의 역할·결재 말('기안', '양도인'), 문서번호 머리('소보-2026-…'), 회사·은행 이름('청솔은행'),
#        '안 돼요'(성 '안' + 말), 법인등록번호(주민번호 모양), 서버 IP(계좌 모양), 주소 끝 괄호 하나 더
#  미탐: 한글로 읽은 전화번호('공일공 팔사칠칠 일이공구'), 로마자 이름('This is Seongyul Kim'),
#        한 글자 이름('채권관리팀 혁입니다', '윤 고객님', '율 님께'), 표 칸에 이름만('| 영결 |')
_ROLE_NOUNS = {"양도인", "양수인", "신청인", "청구인", "위임인", "수임인", "대리인", "보증인", "상속인", "피상속인", "수취인",
               "송금인", "명의인", "예금주", "기안자", "결재자", "검토자", "승인자"}
_FORM_WORDS = {"기안", "검토", "승인", "결재", "합의", "협조", "양도", "양수", "반송", "임계값", "이수일", "이수자", "미이수"}
_DOC_NO_AFTER = re.compile(r"-\s?\d")                        # '소보-2026-3148' 의 머리
# 회사 이름은 바로 붙음('청솔은행'). 띄어 쓴 '… 카드: 1234' 는 다음 항목이라 빼면 안 됨 (synth_hard 주소)
_ORG_AFTER = re.compile(r"(?:은행|카드|캐피탈|증권|저축은행|보험|생명|화재|금고)(?![가-힣A-Za-z:：])|\s(?:Card|Bank)(?![A-Za-z])")
_NOT_PERSON_FORM = re.compile(r"안 ?(?:돼|되|된|됨|됩|될)[가-힣]*")
_CORP_NO_BEFORE = re.compile(r"법인\s?(?:등록)?\s?번호[^\d\n]{0,4}$")
_IPV4 = re.compile(r"(?:25[0-5]|2[0-4]\d|1?\d?\d)(?:\.(?:25[0-5]|2[0-4]\d|1?\d?\d)){3}")
_KO_DIGITS = "공영일이삼사오육칠팔구"
_KO_DIGIT_MAP = str.maketrans({"공": "0", "영": "0", "일": "1", "이": "2", "삼": "3", "사": "4", "오": "5", "육": "6",
                               "칠": "7", "팔": "8", "구": "9"})
_KO_PHONE = re.compile(rf"공일[공영일육칠팔구][ -]?[{_KO_DIGITS}]{{3,4}}[ -]?[{_KO_DIGITS}]{{4}}")
_KO_PHONE_IN = re.compile(rf"(?<![가-힣]){_KO_PHONE.pattern}(?![가-힣])")
_ROMAN_NAME = re.compile(
    r"(?:\bThis is|\bMy name is|\bI am|\bI'm|\bregards,|\bRegards,|\bSincerely,|\bThanks,|\bThank you,|\bBest,|\bDear(?: Mr\.| Ms\.| Mrs\.)?)"
    r"\s+([A-Z][a-z]{1,15}(?:[ -][A-Z][a-z]{1,15}){1,2})\b")
_ROMAN_NOT = re.compile(r"\b(?:Card|Bank|Team|Customer|Service|Support|Center|Centre|Sir|Madam|Company|Corp|Inc|Ltd)\b")
_ONE_INTRO = re.compile(r"(?:팀|부|센터|지점|본부|실)\s([가-힣])(?=(?:입니다|이에요|예요|이고요)(?![가-힣]))")
_ONE_SPACED = re.compile(r"(?:(?<=[.,!?]\s)|(?<=^)|(?<=\n)|(?<=[가-힣]{2}\s))([가-힣])(?=\s(?:고객님|님)(?:께서|께|이|은|의|을)?(?![가-힣]))",
                         re.M)
_ONE_SPACED_NOT = set("전각본귀새옛총현모타이그저해신구원매동당우남여내외제및또더단첫한두세네각고")
# ⑦ 남은 이름 오탐 (2026-11-30, holdout2 개선 후 재탐지에서 찾음)
#  - 따옴표 안 상품 이름: "※ '새봄 한결 플러스' 카드" — 회사 이름 뒤에 상품명이 끼어 _ORG_AFTER 가 못 봄
#  - '정다운 금융 생활'(형용사 + 명사)은 빼지 않음: '정다운 연락처 변경' 같은 실제 이름까지 놓쳐 유출 위험이 더 큼
_QUOTE_OPEN, _QUOTE_CLOSE = "'\"‘“「『", "'\"’”」』"
#    따옴표 안이 이름 하나뿐이면('가온' 상품) 빼지 않음 — synth_hard 정답이 이 꼴을 이름으로 봄
_PRODUCT_AFTER = re.compile(rf"^[^\n{_QUOTE_CLOSE}]{{0,20}}[{_QUOTE_CLOSE}]\s?"
                            r"(?:카드|상품|서비스|적금|예금|대출|요금제|플랜|혜택|이벤트|프로그램|패키지)")


_kiwi = None


def _get_kiwi():
    global _kiwi
    if _kiwi is None:
        from kiwipiepy import Kiwi
        _kiwi = Kiwi()
    return _kiwi


def _word_tags(w):
    return [t.tag for t in _get_kiwi().analyze(w, top_n=1)[0][0]]


def _in_product_quote(text, s):
    """구간이 '…' 따옴표 안에 있고 닫는 따옴표 바로 뒤가 '카드'·'상품' 같은 말 → 상품 이름"""
    before = text[max(0, s["start"] - 20):s["start"]]
    opened = max(before.rfind(q) for q in _QUOTE_OPEN)
    if opened < 0 or "\n" in before[opened:] or any(q in before[opened + 1:] for q in _QUOTE_CLOSE):
        return False
    m = _PRODUCT_AFTER.match(text[s["end"]:s["end"] + 40])
    if not m:
        return False
    inside = before[opened + 1:] + text[s["end"]:s["end"] + m.end()]
    return bool(re.search(r"[가-힣A-Za-z]", re.sub(rf"[{_QUOTE_CLOSE}].*", "", inside, flags=re.S)))


def kiwi_tokens(text):
    """문장 형태소 [(글자, 품사, 시작, 끝)] — 질문 속 이름 오탐 거르기에 씀 (rag.search)"""
    return [(t.form, t.tag, t.start, t.start + t.len) for t in _get_kiwi().tokenize(text)]


def _given_title_spans(text, taken):
    """붙여 쓴 꼴('다운고객님')은 꾸밈말만 빼고 잡음. 띄어 쓴 '○○ 고객'은 꾸밈말('거주 고객', '방문 고객')이 많아
    형태소 분석이 고유명사(NNP)로 볼 때만. 동사·형용사 꼴('따라 고객님')은 모두 뺌"""
    out = []
    for m in _GIVEN_TITLE.finditer(text):
        w, spaced, title = m.group(1), m.group(2), m.group(3)
        if w in _TITLE_MODIFIERS or _DEPT_END.search(w) or w in _NOT_NAME_WORDS:
            continue
        tags = _word_tags(w)
        if any(t.startswith(("V", "E", "J", "X")) for t in tags):
            continue
        if spaced and title == "고객" and tags != ["NNP"]:
            continue
        if any(s["start"] < m.end(1) and m.start(1) < s["end"] for s in taken):
            continue
        out.append({"label": "person", "start": m.start(1), "end": m.end(1)})
    return out


# ④ 문서 안 퍼뜨리기 ('김하늘' 이 탐지된 문서의 '하늘은', '하늘이랑')
#    실전 1 규칙도 같은 문서의 이름만 쓴 표기를 퍼뜨리지만 '하늘'·'보람'처럼 일반 단어면 건너뜀.
#    같은 문서에 성 포함 이름이 실제로 있고, 사람 자리(뒤에 사람에게 붙는 조사)일 때만 일반 단어도 잡는다
_SURNAME_FULL = re.compile(r"[가-힣]{3}")  # 성 1 + 이름 2 (복성·외자 이름은 실전 1 규칙이 따로 다룸)
_PERSON_FOLLOW = re.compile(r"(?:께서|에게서|에게|한테|이랑|하고|님|씨|께|이가|이는|이를|이도|이의|이와|이한테|이에게|"
                            r"이나|이만|이|가|은|는|의|와|과|도|랑|를|을|나|만|까지|부터)(?![가-힣])")


def _given_in_doc_spans(text, taken):
    givens = {}
    for s in taken:
        w = text[s["start"]:s["end"]]
        if s["label"] == "person" and _SURNAME_FULL.fullmatch(w):
            givens[w[1:]] = True
    out = []
    for g in givens:
        if g in _TITLE_MODIFIERS or g in _NOT_NAME_WORDS:
            continue
        for m in re.finditer(rf"(?:(?<![가-힣])|(?<=[팀부실])){re.escape(g)}", text):
            in_cell = re.match(r"[ \t]*\|", text[m.end():m.end() + 3]) and re.search(r"\|[ \t]*$", text[max(0, m.start() - 3):m.start()])
            if not _PERSON_FOLLOW.match(text, m.end()) and not in_cell:  # 표 칸에 이름만 '| 영결 |' (⑥)
                continue
            if any(s["start"] < m.end() and m.start() < s["end"] for s in taken + out):
                continue
            out.append({"label": "person", "start": m.start(), "end": m.end()})
    return out


# ⑤ 한 글자 이름·성 ('린님', '최씨', '장께서', '진이한테')
#    실전 1 규칙은 한 글자를 이름으로 안 봄. 한 글자 + 님·씨·높임 조사, 또는 외자 이름 부르는 꼴('진이한테')만 잡음.
#    '박 대리'처럼 성 + 직함은 팀 라벨 기준에서 대부분 개인정보로 안 봐서(성만으로는 사람을 못 특정) 안 잡음.
#    빼는 말은 국어 쓰임으로: 한 글자 + 님 일반 말(손님·형님…), 대명사(그에게·나한테), 높임 명사·낱말(님께·함께)
_ONE_NAME = re.compile(
    r"(?<![가-힣A-Za-z0-9])([가-힣])(?:"
    r"(?P<hon>님|\s?씨)"
    r"|(?P<prt>께서|께|에게|한테)"
    r"|(?P<call>이(?:한테|에게|랑|하고|께서))"
    r")(?:께서|에게|한테|이랑|이나|께|이|가|은|는|의|과|와|도|을|를|만|나|랑|하고|이고)?(?![가-힣])")
_ONE_NOT_HON = set("아손형누따해달별주임")        # 아님·손님·형님·누님·따님·해님·달님·별님·주님·임님
_ONE_PRONOUN = set("그이나너저제내네걔쟤얘누")    # 그에게·이한테·나한테·누구
_ONE_NOT_PRT = set("함님씨분")                    # 함께(낱말)·님께·씨께서·분께 (높임 명사 뒤 조사)
_ONE_NOT_CALL = set("아누오고어사나많깊높같")      # 아이한테·누이에게·오이랑 …


def _one_char_spans(text, taken):
    out = []
    for m in _ONE_NAME.finditer(text):
        c = m.group(1)
        if m.group("hon") and c in _ONE_NOT_HON:
            continue
        if m.group("prt") and c in _ONE_PRONOUN | _ONE_NOT_PRT:
            continue
        if m.group("call") and c in _ONE_NOT_CALL | _ONE_PRONOUN:
            continue
        if any(s["start"] < m.end(1) and m.start(1) < s["end"] for s in taken):
            continue
        out.append({"label": "person", "start": m.start(1), "end": m.end(1)})
    return out


def _taken(spans, a, b):
    return any(s["start"] < b and a < s["end"] for s in spans)


def _roman_name_spans(text, spans):
    """영문 메일의 로마자 이름 ('This is Seongyul Kim', 'Best regards,\\nYumin Koo'). 모델은 'Yumin' 만 잡는 일이 많아서
    겹치는 이름 구간은 이 전체 구간으로 바꿈. 회사·부서 말('Saebom Card', 'Customer Service')은 뺌"""
    out = list(spans)
    for m in _ROMAN_NAME.finditer(text):
        a, b = m.span(1)
        if _ROMAN_NOT.search(m.group(1)) or _ORG_AFTER.match(text[b:b + 8]):
            continue
        if any(s["start"] < b and a < s["end"] and s["label"] != "person" for s in out):
            continue
        out = [s for s in out if not (s["start"] < b and a < s["end"])] + [{"label": "person", "start": a, "end": b}]
    return sorted(out, key=lambda s: (s["start"], s["end"]))


def _ko_phone_spans(text, taken):
    return [{"label": "phone_number", "start": m.start(), "end": m.end()}
            for m in _KO_PHONE_IN.finditer(text) if not _taken(taken, m.start(), m.end())]


def _one_char_extra_spans(text, taken):
    """한 글자 이름 더: '채권관리팀 혁입니다'(소속 + 한 글자 + 입니다), '윤 고객님'·'율 님께'(띄어 쓴 호칭).
    관형사·대명사 한 글자('전 고객님', '각 고객님', '이 님')는 뺌"""
    out = []
    for m in _ONE_INTRO.finditer(text):
        if not _taken(taken + out, m.start(1), m.end(1)):
            out.append({"label": "person", "start": m.start(1), "end": m.end(1)})
    for m in _ONE_SPACED.finditer(text):
        if m.group(1) in _ONE_SPACED_NOT or _taken(taken + out, m.start(1), m.end(1)):
            continue
        out.append({"label": "person", "start": m.start(1), "end": m.end(1)})
    return out


def _num_label(digits):
    if len(digits) == 13 and digits[2:4] <= "12" and digits[2:4] != "00" and "01" <= digits[4:6] <= "31" and digits[6] in "1234":
        return "resident_registration_number"
    if digits.startswith("0") and 9 <= len(digits) <= 11:
        return "phone_number"
    if 14 <= len(digits) <= 16:
        return "card_number"
    return "account_number"


def complete_spans(text, spans):
    """탐지 결과 보완: 이름 오탐 빼기 + 성 없는 이름 + 호칭 + 라벨 없는 긴 숫자. 여러 번 불러도 결과가 같음"""
    out = []
    for s in spans:
        w, after = text[s["start"]:s["end"]], text[s["end"]:s["end"] + 8]
        if s["label"] == "email" and not _EMAIL_SHAPE.search(w):
            continue  # 모델이 'Su【b】ject' 같은 조각을 이메일로 냄. @·at·골뱅이 + 도메인 점이 있어야 이메일
        if s["label"] == "person" and (_VERB_FORM.fullmatch(w) or _NOT_PERSON_FORM.fullmatch(w)):
            continue  # '반송된 고객', '연체된 고객', '카드가 안 돼요' — 뒤에 호칭이 있어도 이름 아님
        if s["label"] in ("person", "address") and _ORG_AFTER.match(after):
            continue  # '청솔은행', '가람은행', 'Saebom Card' — 회사 이름
        if s["label"] == "person" and _DOC_NO_AFTER.match(after):
            continue  # '소보-2026-3148' 문서번호 머리
        if s["label"] == "person" and _in_product_quote(text, s):
            continue  # "'새봄 한결 플러스' 카드" — 상품 이름
        if s["label"] == "person" and not _TITLE_AFTER.match(after[:6]):
            if (_LAW_ABBR.fullmatch(w) or (after[:1] == "법" and len(w) == 2) or w in _NOT_NAME_WORDS
                    or w in _ROLE_NOUNS or w in _FORM_WORDS or (w + after[:1]) in _ROLE_NOUNS):
                continue
        if s["label"] == "resident_registration_number" and _CORP_NO_BEFORE.search(text[max(0, s["start"] - 16):s["start"]]):
            continue  # 법인등록번호는 개인정보 아님 (모양은 주민번호와 같음)
        if s["label"] in ("account_number", "phone_number", "card_number") and _IPV4.fullmatch(w):
            continue  # 서버 IP
        if s["label"] == "address" and w.endswith(")") and w.count(")") > w.count("("):
            s = {**s, "end": s["end"] - 1}  # '(치평동))' 끝 괄호 하나 더
        if s["label"] == "person" and (m := _TITLE_TAIL.search(w)):
            s = {**s, "end": s["start"] + m.start()}  # '변혁 사원', '육나연 님' — 직급·호칭까지 이름으로 잡음
        out.append(s)
    out = _roman_name_spans(text, out)
    out += _ko_phone_spans(text, out)
    out += _given_title_spans(text, out)
    out += _given_in_doc_spans(text, out)
    out += _one_char_spans(text, out)
    out += _one_char_extra_spans(text, out)
    for m in _GUARD_NUM.finditer(text):
        v, digits = m.group(), re.sub(r"\D", "", m.group())
        if len(digits) < 9 or _GUARD_DATE.fullmatch(v) or _IPV4.fullmatch(v):
            continue
        if any(s["start"] < m.end() and m.start() < s["end"] for s in out):
            continue
        before, after = text[max(0, m.start() - 16):m.start()], text[m.end():m.end() + 12]
        if (_ID_SHAPE.fullmatch(v) or _ID_LABEL_BEFORE.search(before) or _ID_LABEL_AFTER.match(after)
                or _ID_PREFIX.search(before)):
            continue
        out.append({"label": _num_label(digits), "start": m.start(), "end": m.end()})
    return sorted(out, key=lambda s: (s["start"], s["end"]))


def is_form_word(w):
    """양식의 역할·결재 말 (날짜·자리 말이 붙은 것도: 기안일, 승인자)"""
    w = w.strip()
    return w in _ROLE_NOUNS | _FORM_WORDS or re.sub(r"(?:일자|일시|일|자|란)$", "", w) in _FORM_WORDS


def detect_output(text):
    """출력 재검사용 탐지 (LLM 답변). 적재용 detect() 와 다르게 정상 답변을 가리지 않는 쪽을 우선한다.
      - 이름: 토큰 분류 모델만. 규칙 기반은 LLM 답변의 '위임인'·'송금인'·'인사팀' 같은 항목 이름을 이름으로 잡음
      - 번호·이메일·주소: 모델 + 규칙(정규식) — 형식 변형에 강하고 오탐이 거의 없음
    holdout 질의 88개 답변 기준: 적재용 탐지기 오탐 9건 → 0건, 일부러 섞은 원문 개인정보 12/12 잡음."""
    det = _get_detector()  # detector 폴더를 sys.path 에 넣으므로 아래 import 보다 먼저
    from common import dedupe
    from make_union import union_entities
    model = dedupe(text, det.token.detect(text))
    rules = [e for e in dedupe(text, det.rules.detect(text)) if e["label"] != "person"]
    return [{"label": e["label"], "start": e["start"], "end": e["end"]}
            for e in dedupe(text, union_entities([rules, model]))]


# ---------------------------------------------------------------- API 로 보내기 직전 마지막 차단
# 탐지기가 놓친 값이 임베딩·LLM API 로 가지 않게, 토큰 밖에 남은 개인정보 '모양'을 탐지기와 상관없이 가린다.
#   숫자 9자리 이상(하이픈·점·공백 하나로 나뉜 것 포함) = 전화·계좌·카드·주민번호 모양. 날짜(8자리)·금액(쉼표)·접수번호는 남음
#   이메일 모양
# 영문·숫자 경계만 본다 — 한글 바로 앞뒤('620053981703관련')도 잡고, 토큰 안의 16진수('<ACCOUNT_c007d0f3>')는 건드리지 않음
GUARD_MARK = "<MASKED>"
_GUARD_NUM = re.compile(r"(?<![A-Za-z0-9_<])\d+(?:[-. ]\d+)*(?![A-Za-z0-9_])")
# 날짜 + 시각의 시('2026-09-16 18:14' 의 '2026-09-16 18')는 10자리라도 남김. 경찰청 사건번호('2026-623736')는 가려짐 (지나치게 가리는 쪽)
_GUARD_DATE = re.compile(r"(?:19|20)\d{2}[-.]\d{1,2}[-.]\d{1,2}(?: \d{1,2})?")
_GUARD_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")


def guard(text):
    """(가린 글, 가린 개수). config.API_GUARD 가 꺼져 있으면 그대로."""
    if not config.API_GUARD:
        return text, 0
    n = 0

    def num(m):
        nonlocal n
        if sum(c.isdigit() for c in m.group()) < 9 or _GUARD_DATE.fullmatch(m.group()):
            return m.group()
        n += 1
        return GUARD_MARK

    text = _GUARD_NUM.sub(num, text)
    text, k = _GUARD_EMAIL.subn(GUARD_MARK, text)
    return text, n + k


# ---------------------------------------------------------------- 정규화
# 토큰 접두어. 길면 LLM 프롬프트가 지저분해지므로 짧게
PREFIX = {
    "person": "PERSON", "phone_number": "PHONE", "email": "EMAIL", "address": "ADDRESS",
    "resident_registration_number": "RRN", "account_number": "ACCOUNT", "card_number": "CARD",
    "organization": "ORG",
}

# 시·도 정식 명칭 → 줄임말 ('서울특별시 종로구' 와 '서울 종로구' 를 같게)
_SIDO = [
    ("서울특별시", "서울"), ("서울시", "서울"), ("부산광역시", "부산"), ("대구광역시", "대구"),
    ("인천광역시", "인천"), ("광주광역시", "광주"), ("대전광역시", "대전"), ("울산광역시", "울산"),
    ("세종특별자치시", "세종"), ("경기도", "경기"), ("강원특별자치도", "강원"), ("강원도", "강원"),
    ("충청북도", "충북"), ("충청남도", "충남"), ("전북특별자치도", "전북"), ("전라북도", "전북"),
    ("전라남도", "전남"), ("경상북도", "경북"), ("경상남도", "경남"), ("제주특별자치도", "제주"),
]


def _digits(s):
    return re.sub(r"\D", "", s)


def normalize(label, value):
    """표기만 다른 같은 값을 하나로 모은다. 너무 공격적으로 지우면 다른 값끼리 합쳐지므로 라벨별로 필요한 만큼만."""
    v = unicodedata.normalize("NFKC", value).strip()
    if label == "person":
        return re.sub(r"\s+", "", v)                      # '윤 선영' → '윤선영' (조사는 탐지기가 이미 뗌)
    if label == "phone_number":
        d = _digits(v.translate(_KO_DIGIT_MAP)) if _KO_PHONE.fullmatch(v) else _digits(v)  # '공일공 …' 읽은 꼴도 숫자로
        # 010-1234-5678 / 010.1234.5678 / 01012345678
        return "0" + d[2:] if d.startswith("82") else d   # +82 10-… → 010…
    if label in ("resident_registration_number", "account_number", "card_number"):
        return _digits(v)                                 # 하이픈·공백 차이 제거
    if label == "email":
        return v.lower()
    if label == "address":
        return _normalize_address(v)
    return re.sub(r"\s+", "", v)


def _normalize_address(v):
    """주소: 띄어쓰기는 남기고(공백 하나로) 표기 차이만 맞춘다.
    띄어쓰기를 다 지우면 '종로3길 18 3층'과 '종로3길 1 83층'이 같은 토큰이 되므로 숫자 사이 구분은 유지.
    원래 표기는 vault.token_map.originals·display 에 그대로 있으므로 복원과는 무관하다."""
    v = re.sub(r"^\s*[(（]\d{5}[)）]\s*", "", v)        # 우편번호 '(05299) ' 제거 (있든 없든 같은 주소)
    for long, short in _SIDO:                          # 시·도 정식 명칭 → 줄임말 (우편번호를 뗀 뒤)
        if v.startswith(long):
            v = short + v[len(long):]
            break
    v = re.sub(r"[\s,]+", " ", v).strip()              # 쉼표 → 공백, 연속 공백 → 하나
    v = re.sub(r"(?<=[로길])\s+(?=\d)", "", v)          # '도담길 125' → '도담길125' (도로명+건물번호)
    v = re.sub(r"(?<=\d)\s+(?=(?:동|호|층)(?:\s|$))", "", v)  # '3 층' → '3층'
    v = re.sub(r"(\d+동)(?=\d)", r"\1 ", v)             # '110동905호' → '110동 905호'
    return v


# 두 글자 성 (이름이 4글자 이상일 때만 두 글자 성으로 봄)
_SURNAME2 = ("남궁", "황보", "제갈", "선우", "독고", "사공", "서문", "동방")


def split_name(name):
    """'문시우' → ('문', '시우'), '남궁하율' → ('남궁', '하율'). 2글자 이하는 성 없는 이름으로 봄 → ('', name).
    외자 이름('안윤')도 2글자라 성 없는 이름과 구별할 수 없으므로 검색 토큰은 양쪽 모두 만든다."""
    if len(name) >= 4 and name[:2] in _SURNAME2:
        return name[:2], name[2:]
    if len(name) >= 3:
        return name[:1], name[1:]
    return "", name


# 주소 조각: 시군구, 도로명+번호, 동·호·층 (띄어쓰기 차이 없이 비교하려고 공백 제거)
_ADDR_PART = re.compile(r"[가-힣]+(?:시|군|구)(?=\s|$|,)|[가-힣0-9]+(?:로|길)\s*\d+(?:-\d+)?|\d+동(?=\s|$|,)|\d+호|\d+층")


def address_parts(value):
    v = unicodedata.normalize("NFKC", value)  # 시·도 줄임말 통일 후 조각 추출
    for long, short in _SIDO:
        if v.startswith(long):
            v = short + v[len(long):]
            break
    return sorted({re.sub(r"\s+", "", m.group()) for m in _ADDR_PART.finditer(v)})


# ---------------------------------------------------------------- 가명처리
def _hmac(msg):
    if not config.HMAC_KEY:
        raise RuntimeError("HMAC_KEY 가 비어 있습니다. .env 에 팀 공용 키를 넣으세요.")
    return hmac.new(config.HMAC_KEY.encode(), msg.encode(), hashlib.sha256).hexdigest()[:8]


def make_token(label, normalized, person_key=None):
    msg = f"{label}|{normalized}" + (f"|{person_key}" if label == "person" and person_key else "")
    return f"<{PREFIX.get(label, label.upper())}_{_hmac(msg)}>"


def name_token(name):
    return f"<NAME_{_hmac('name|' + name)}>"


def given_token(given):
    return f"<GIVEN_{_hmac('given|' + given)}>"


def addr_part_token(part):
    return f"<ADDRP_{_hmac('addrp|' + part)}>"


def search_tokens(record):
    """청크 tokens 배열에만 넣는 보조 토큰 (본문 masked_text 에는 넣지 않음)."""
    if record["label"] == "person":
        return [name_token(record["normalized"]), given_token(split_name(record["normalized"])[1])]
    if record["label"] == "address":
        return [addr_part_token(p) for p in address_parts(record["original"])]
    return []


def pseudonymize(text, spans):
    """spans 에 person_resolve 가 붙인 "normalized"(이름만 쓴 표기를 성 포함 이름으로 펼친 값), "person_key" 가 있으면 사용."""
    records, out, last = [], [], 0
    for s in _drop_overlaps(spans):
        original = text[s["start"]:s["end"]]
        normalized = s.get("normalized") or normalize(s["label"], original)
        if not normalized:  # 숫자 라벨인데 숫자가 하나도 없는 경우 등: 원문 기준으로라도 가린다
            normalized = original
        token = make_token(s["label"], normalized, s.get("person_key"))
        out += [text[last:s["start"]], token]
        last = s["end"]
        rec = {"label": s["label"], "start": s["start"], "end": s["end"],
               "original": original, "normalized": normalized, "token": token}
        for k in ("person_key", "basis", "role", "aff"):
            if k in s:
                rec[k] = s[k]
        rec["search_tokens"] = search_tokens(rec)
        records.append(rec)
    out.append(text[last:])
    return "".join(out), records


def _drop_overlaps(spans):
    """겹치는 구간은 먼저 시작하고 더 긴 것을 남깁니다."""
    kept, end = [], -1
    for s in sorted(spans, key=lambda s: (s["start"], -(s["end"] - s["start"]))):
        if s["start"] >= end:
            kept.append(s)
            end = s["end"]
    return kept


IS_DEMO = False
