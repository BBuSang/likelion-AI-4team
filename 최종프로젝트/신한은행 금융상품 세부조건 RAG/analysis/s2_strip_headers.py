"""2-2 반복 문구(인쇄 장식) 제거 — LLM 없음.

입력: data/text_v2/{파일명}.txt (표 재추출 s40, 없으면 data/text) (쪽 표시 '=== p.N ===' 포함)
출력: data/stage/s2/{doc_id}.txt (쪽 표시 유지)
로그: data/meta/s2_removed.csv  (doc_id, page, rule, line) — 지운 줄을 전부 남겨 되돌리기·메타 추출에 사용

지우는 것 (쪽 머리·꼬리에 반복되는 인쇄 장식만):
  review     준법감시인 사전심사필 제2026-…호            (위치 무관, 줄 전체가 이 형식일 때)
  valid      (2026. 07. 15 ~ 2027. 07. 14) 유효기간 줄     (위치 무관, 줄 전체가 이 형식일 때)
  notice     ※ 이 약관/계약서는 금융소비자 보호에 관한 법률 등 … 제공됩니다.
  form       5-202-0012(21.0×29.7) 중질지… / NCR용지 / 5-xxx-xxxx (2026.06 개정) 서식 번호
  eco        신한은행은 친환경용지를 사용합니다.
  copy_mark  은 행 용 / 고 객 용 (사본 표시; 사본 자체는 2-3에서 처리)
  page_code  (11-3), (5-1), - 3 -, 3/7, (3/7)             (쪽 머리·꼬리 3줄 안에서만)
  page_num   쪽 번호와 같은 숫자 한 줄                     (쪽 마지막 2줄 안에서만)
  bank_head  '신한은행' 한 단어 줄                          (쪽 첫 3줄 안에서만)
제어문자(\x07 등, 화면에 ☒로 보임)는 쪽마다 지움 (글자 수 보존 검사와 무관한 비인쇄 문자)
글자 정리 (근거 화면 형식 점검 s52 에서 찾은 것):
  NUL → 공백     한 PDF(D066)는 띄어쓰기를 NUL 문자로 저장 — 제어문자로 지우면 '1년을365일'처럼 붙음
  글꼴 전용 문자 체크박스(□)·₩·(인)·글머리 기호(●▪•)로 바꾸고 장식 아이콘(U+F000)은 지움 (원본 쪽 그림으로 모양 확인)
줄 정리 (쪽마다, 로그 rule 이름):
  dup_line       같은 줄이 바로 이어 반복 (한글 3자+)이고 PDF 에서 같은 자리에 겹쳐 그린 글 (굵게 보이려 겹쳐 그린 곳 —
                 다른 자리에 같은 글이 있는 도식의 두 칸 'D103 만기일 당시 일반정기예금'은 둠)
  page_code_mid  쪽 중간에 남은 쪽 번호 '(9-8)' 한 줄 / 줄 끝에 붙은 '(3-1) 5-202-0477(…) NCR용지…' 서식 번호
  hr_line        긴 구분선(-·_ 10개+) 한 줄
  br_text        표 밖 글의 <br> → 줄바꿈 (표 칸 안 <br> 은 둠)
  heading_split  한 줄에 md 제목(#)이 여럿이면 나눔, 제목 글이 50자 넘으면(본문까지 들어간 제목) # 를 뗌
  article_split  '제26조〔위법계약의 해지〕금융소비자는 …'처럼 조 제목 뒤에 본문이 붙은 줄 → 제목 줄과 본문 줄로 나눔 (섹션 제목에 본문이 섞이던 곳)
  particle_join  떨어진 조사 '받 을'·'서비스 를'·'설명서 는' → 붙임 (줄 끝 조사와 '은'은 뺌: '은행' 줄바꿈·은(銀) 거래)
md 표 정리 (문서 전체, 로그 rule 이름 — 쪽이 넘어가는 표·머리글 없이 뽑힌 표):
  table_cont     쪽 끝 표가 다음 쪽 '행 + 구분선'으로 이어지면: 같은 머리글이면 지우고, 칸 하나만 찬 이어짐 행은 앞 행 칸에 붙이고,
                 그 밖에는 구분선만 지움 (다음 쪽 첫 행을 머리글로 잘못 뽑은 곳 — D012 '의 지급', D161 '만기전일까지 유지한 경우')
  table_head     머리글 없는 표 행: 바로 앞 줄들이 칸 수만큼의 짧은 줄이면 머리글로 (D102 '항목/우대 요건/우대이자율'), 아니면 첫 행 뒤에 구분선
  table_split    표 중간에 칸 수가 다른 행(구분선 없음)이 두 줄 이상 이어지면 새 표로 나눔 (D062 '연소득 | 1.3억원 이하 | 1.3억원 초과')
  table_pad      빈 머리글 '|||' 칸 수를 본문 칸 수에 맞춤
  vertical_join  한 글자씩 끊긴 세로 글 줄(3줄+) → 한 줄 ('계/산/방/법' → '계산방법')
지우지 않는 것: 특약 시행 문구(부칙), '구 분/내 용', '거래조건(계속)', 목차 번호 줄 → 2-5에서 구조로 사용
"""
import csv
import re
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEXT, OUT, META = ROOT / "data" / "text", ROOT / "data" / "stage" / "s2", ROOT / "data" / "meta"
if (ROOT / "data" / "text_v2").exists():
    TEXT = ROOT / "data" / "text_v2"   # 표·도식 쪽을 md 로 재추출한 글 (s40). 원래 PyMuPDF 글은 data/text 에 그대로

ANY_POS = [
    ("review", re.compile(r"^준법감시인\s*(?:사전)?\s*(?:심사|심의)\s*필\s*제?\s*[\d\s-]+호$")),
    ("valid", re.compile(r"^\(\s*\d{4}\s*\.\s*\d{1,2}\s*\.\s*\d{1,2}\s*\.?\s*~\s*\d{4}\s*\.\s*\d{1,2}\s*\.\s*\d{1,2}\s*\.?\s*\)$")),
    ("notice", re.compile(r"^※\s*이\s*(?:약관|계약서|특약)[은는]\s*금융소비자\s*보호에\s*관한\s*법률.*제공됩니다\.?$")),
    ("form", re.compile(r"^\d-\d{3}-\d{4}\s*\(.*(?:중질지|NCR용지|개정).*$")),
    ("eco", re.compile(r"^신한은행은\s*친환경용지를\s*사용합니다\.?$")),
    ("copy_mark", re.compile(r"^(?:은\s*행|고\s*객)\s*용$")),
]
CONTROL = re.compile(r"[\x01-\x08\x0b\x0c\x0e-\x1f\x7f]")   # \x00 은 공백으로 (아래 CHAR_MAP)
CHAR_MAP = {"\x00": " ", "\ue22d": "□", "\ue229": "□", "\ue284": "□", "\ue241": "₩", "\ue36f": "(인)",
            "\uf06c": "●", "\uf0a7": "▪", "\uf0b7": "•", "\uf000": ""}
TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$")
FORM_TAIL = re.compile(r"(?:\s*\(\d{1,2}-\d{1,2}\))?\s*\d-\d{3}-\d{4}\s*\(.*(?:NCR용지|중질지).*$")
# 줄 끝의 '은'은 다음 줄 '행'과 이어지는 '은행'일 수 있어 뒤에 글이 이어질 때만, '은'은 은(銀) 거래 문서와 헷갈려 뺌
ARTICLE_BODY = re.compile(r"^(\s*제\s*\d+\s*조(?:의\s*\d+)?\s*[〔【][^〕】]{1,20}[〕】])\s*(\S.{20,})$")
PARTICLE = re.compile(r"(?<=[가-힣]) (는|을|를)(?=[\s,.)]\S)")


def overlaid(pdf_path: Path, pno: int, text: str) -> bool:
    """PDF 쪽에서 이 글이 같은 자리에 겹쳐 그려졌나 (굵게 보이려 겹쳐 그린 글 — 다른 자리의 같은 글은 도식의 두 칸)"""
    import pymupdf
    if pdf_path not in _PDF:
        _PDF[pdf_path] = pymupdf.open(pdf_path)
    pg = _PDF[pdf_path][pno - 1]
    rs = pg.search_for(text.strip())
    if any(abs(a.x0 - b.x0) < 3 and abs(a.y0 - b.y0) < 3 for i, a in enumerate(rs) for b in rs[i + 1:]):
        return True
    # 글자 층에 띄어쓰기가 없어 search_for 로 못 찾는 글 ('투자수익사례(단순예시)'): PDF 줄 글을 공백 없이 비교
    want = re.sub(r"\s", "", text)
    pos = [l["bbox"] for b in pg.get_text("dict")["blocks"] for l in b.get("lines", [])
           if re.sub(r"\s", "", "".join(s["text"] for s in l["spans"])) == want]
    return any(abs(a[0] - b[0]) < 3 and abs(a[1] - b[1]) < 3 for i, a in enumerate(pos) for b in pos[i + 1:])


_PDF = {}
PAGE_CODE = re.compile(r"^(?:\(\s*\d{1,2}\s*-\s*\d{1,2}\s*\)|-\s*\d{1,3}\s*-|\(?\s*\d{1,3}\s*/\s*\d{1,3}\s*\)?)$")


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def strip_page(lines: list[str], page_no: int):
    """한 쪽의 줄 목록 → (남길 줄, 지운 (rule, line) 목록)"""
    idx = [i for i, l in enumerate(lines) if l.strip()]
    head, tail = set(idx[:3]), set(idx[-3:])
    last2 = set(idx[-2:])
    keep, removed = [], []
    for i, raw in enumerate(lines):
        s = re.sub(r"\s+", " ", raw).strip()
        rule = None
        if s:
            for name, pat in ANY_POS:
                if pat.match(s):
                    rule = name
                    break
            if rule is None and (i in head or i in tail) and PAGE_CODE.match(s):
                rule = "page_code"
            if rule is None and i in last2 and s == str(page_no):
                rule = "page_num"
            if rule is None and i in head and s == "신한은행":
                rule = "bank_head"
        if rule:
            removed.append((rule, s))
        else:
            keep.append(raw)
    return keep, removed


def cells(row: str) -> list[str]:
    """md 표 행의 칸 (앞뒤 '|' 하나씩만 뗌 — 빈 칸 유지)"""
    r = row.strip()
    return [c.strip() for c in r[1:-1].split("|")]


def mkrow(cs: list[str]) -> str:
    return "| " + " | ".join(cs) + " |"


MD_SEP = re.compile(r"^\s*\|(\s*:?-{2,}:?\s*\|)+\s*$")


def fix_tables(text: str):
    """md 표 정리 (위 설명의 table_cont … table_pad) — 쪽 표시 줄 '=== p.N ===' 는 그대로 두고 건너뜀 → (글, 로그)"""
    L, log = text.split("\n"), []
    is_row = lambda l: bool(TABLE_ROW.match(l))  # noqa: E731
    is_sep = lambda l: bool(MD_SEP.match(l))  # noqa: E731
    is_mark = lambda l: l.startswith("=== p.")  # noqa: E731
    # 1) 쪽을 넘는 표
    i = 0
    while i < len(L):
        if is_mark(L[i]):
            a = i - 1
            while a >= 0 and not L[a].strip():
                a -= 1
            b = i + 1
            while b < len(L) and not L[b].strip():
                b += 1
            if a >= 1 and b + 1 < len(L) and is_sep(L[a]) and is_row(L[a - 1]) and is_row(L[b]) and is_sep(L[b + 1]) \
                    and len(cells(L[b])) == len(cells(L[a - 1])):
                log.append(("table_cont", L[b + 1]))         # 쪽 끝에 머리글만 있고 본문은 다음 쪽 (D160)
                del L[b + 1]
            elif a >= 0 and b + 1 < len(L) and is_row(L[a]) and not is_sep(L[a]) and is_row(L[b]) and is_sep(L[b + 1]):
                h = a
                while h > 0 and is_row(L[h - 1]):
                    h -= 1
                head, last, r = cells(L[h]), cells(L[a]), cells(L[b])
                if len(r) == len(last):
                    if r == head or not any(r):            # 같은 머리글 반복 · 빈 머리글 행
                        log.append(("table_cont", L[b]))
                        del L[b:b + 2]
                    elif sum(1 for x in r if x) == 1:
                        merged = [(x + " " + y).strip() if y else x for x, y in zip(last, r)]
                        log.append(("table_cont", L[b]))
                        L[a] = mkrow(merged)
                        del L[b:b + 2]
                    else:
                        log.append(("table_cont", L[b + 1]))
                        del L[b + 1]
                    # 쪽 사이 빈 줄 대신 표가 이어지도록 (s5 는 쪽이 바뀌는 빈 줄은 남기지 않음)
        i += 1
    # 2) 머리글 없는 표 · 3) 칸 수가 다른 행 · 4) 빈 머리글 칸 맞춤
    out, i = [], 0
    while i < len(L):
        if is_row(L[i]) and not is_sep(L[i]):
            j = i
            while j < len(L) and is_row(L[j]):
                j += 1
            block = L[i:j]
            prev = [k for k in range(len(out) - 1, -1, -1) if out[k].strip() and not is_mark(out[k])][:1]
            cont = prev and is_row(out[prev[0]])                       # 쪽을 넘어 앞 표에 이어지는 행
            if not cont and not (len(block) > 1 and is_sep(block[1])):
                n = len(cells(block[0]))
                tail = [k for k in range(len(out) - 1, -1, -1) if out[k].strip() and not is_mark(out[k])][:n]
                if len(tail) == n and n >= 2 and all(len(out[k].strip()) <= 20 and "|" not in out[k] for k in tail):
                    hdr = [out[k].strip() for k in sorted(tail)]
                    for k in sorted(tail, reverse=True):
                        del out[k]
                    out += [mkrow(hdr), "|" + "---|" * n]
                    log.append(("table_head", " / ".join(hdr)))
                else:
                    block = [block[0], "|" + "---|" * n] + block[1:]
                    log.append(("table_head", block[0]))
            if len(block) > 1 and is_sep(block[1]):
                n = max(len(cells(r)) for r in block[2:]) if block[2:] else len(cells(block[0]))
                if not any(cells(block[0])) and len(cells(block[0])) < n:
                    block[0], block[1] = mkrow([""] * n), "|" + "---|" * n
                    log.append(("table_pad", L[i]))
                n0, k, nb = len(cells(block[0])), 2, [block[0], block[1]]
                while k < len(block):
                    r = block[k]
                    if is_sep(r):
                        nb.append(r)
                    elif len(cells(r)) != n0 and k + 1 < len(block) and len(cells(block[k + 1])) == len(cells(r)) \
                            and not is_sep(block[k + 1]):          # 칸 수가 다른 행이 두 줄 이상 이어질 때만 (병합 칸 한 줄은 둠)
                        nb += ["", r, "|" + "---|" * len(cells(r))]
                        n0 = len(cells(r))
                        log.append(("table_split", r))
                    else:
                        nb.append(r)
                    k += 1
                block = nb
            out += block
            i = j
        else:
            out.append(L[i])
            i += 1
    return "\n".join(out), log


# 그래프 글 (그림 없이는 뜻이 없는 축 눈금·라벨 — 사용자 결정 2026-11-26: 뜻 없는 그래프 글은 검색·화면에서 뺌)
#  중도해지이자 계단 그래프 축 '신규일 1개월 3개월 … 만기일' + 라벨 '연 0.10%' (라벨이 화살표로 축 앞에 붙은 한 줄도 — D149 '연 0.10% → 신규일 → … → 만기일')
#  만기후 이자율 계단 그래프 축 '만기일 1개월 6개월 6개월초과' + 라벨(위 본문 되풀이) '만기일 당시 가입기간별 / 일반정기적금 이자율의 1/2 / (단, 최저금리 연 0.10%) …'
GRAPH_AX1 = re.compile(r"^\s*(?:연\s*0\.10%\s*→\s*)?신규일[\s\u3000→]+1\s*개월[\s\u3000→]+3\s*개월.*만기일\s*$")
GRAPH_AX2 = re.compile(r"^\s*만기일[\s\u3000→].*6\s*개월\s*초과\s*$")
GRAPH_LABEL = re.compile(r"^\s*(?:(?:만기일\s*당시\s*가입기간별|일반정기(?:적금|예금)\s*(?:연\s*)?이자율의\s*1/[24]|\(단,\s*최저금리\s*(?:연\s*)?0\.10%\)|연\s*0\.10%)\s*)+$")
GRAPH_TAIL = re.compile(r"(\(단,\s*최저\s*연\s*0\.10%\))\s+연\s*0\.10%\s*$")


def graph_labels(lines: list[str]):
    """그래프 축 줄과 그 바로 위 라벨 줄을 뺌 (빈 줄만 사이에 있을 때) → (줄, 로그)"""
    drop, log = set(), []
    for k, l in enumerate(lines):
        if not (GRAPH_AX1.match(l) or GRAPH_AX2.match(l)):
            continue
        drop.add(k)
        log.append(("graph_text", l))
        j = k - 1
        while j >= 0 and (not lines[j].strip() or GRAPH_LABEL.match(lines[j])):
            if lines[j].strip():
                drop.add(j)
                log.append(("graph_text", lines[j]))
            j -= 1
        if j >= 0 and GRAPH_TAIL.search(lines[j]):
            log.append(("graph_text", lines[j]))
            lines[j] = GRAPH_TAIL.sub(r"\1", lines[j])
    return [l for k, l in enumerate(lines) if k not in drop], log


def tidy_page(lines: list[str], pdf_path: Path = None, pno: int = 0):
    """줄 정리 (위 설명의 dup_line … particle_join) → (정리한 줄, (rule, 원래 줄) 목록)"""
    out, log = [], []
    for raw in lines:
        if TABLE_ROW.match(raw):
            out.append(raw)
            continue
        line = raw
        if re.fullmatch(r"\s*(?:-{10,}|_{10,}|\*{10,})\s*", line):
            log.append(("hr_line", raw))
            continue
        if PAGE_CODE.match(line.strip()) and re.fullmatch(r"\s*\(\s*\d{1,2}\s*-\s*\d{1,2}\s*\)\s*", line):
            log.append(("page_code_mid", raw))
            continue
        if FORM_TAIL.search(line):
            line = FORM_TAIL.sub("", line)
            log.append(("page_code_mid", raw))
        if re.search(r"<br\s*/?>", line, re.I):
            line = re.sub(r"\s*<br\s*/?>\s*", "\n", line, flags=re.I)
            log.append(("br_text", raw))
        if line.lstrip().startswith("#"):
            parts = re.split(r"\s+(?=#{1,6}\s)", line.strip())
            new = []
            for p in parts:
                m = re.match(r"^(#{1,6})\s+(.*)$", p)
                new.append(m.group(2) if m and len(m.group(2)) > 50 else p)
            if "\n".join(new) != line.strip():
                log.append(("heading_split", raw))
                line = "\n".join(new)
        if ARTICLE_BODY.match(line):
            line = ARTICLE_BODY.sub(r"\1\n\2", line)
            log.append(("article_split", raw))
        if PARTICLE.search(line):
            log.append(("particle_join", raw))
            line = PARTICLE.sub(r"\1", line)
        for l in line.split("\n"):
            if out and l.strip() and l.strip() == out[-1].strip() and len(re.findall(r"[가-힣]", l)) >= 3 and pdf_path and overlaid(pdf_path, pno, l):
                log.append(("dup_line", l))
                continue
            out.append(l)
    res, k = [], 0
    while k < len(out):                                        # vertical_join
        j = k
        while j < len(out) and re.fullmatch(r"\s*[가-힣]\s*", out[j]):
            j += 1
        if j - k >= 3:
            res.append("".join(x.strip() for x in out[k:j]))
            log.append(("vertical_join", " ".join(x.strip() for x in out[k:j])))
            k = j
        else:
            res.append(out[k])
            k += 1
    return res, log


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    log = []
    for d in csv.DictReader(open(META / "documents.csv")):
        text = CONTROL.sub("", nfc((TEXT / f"{Path(d['file']).stem}.txt").read_text()))
        text = text.translate(str.maketrans(CHAR_MAP))
        parts = re.split(r"^=== p\.(\d+) ===$", text, flags=re.M)
        out = [parts[0]]
        for k in range(1, len(parts), 2):
            pno, body = int(parts[k]), parts[k + 1]
            keep, removed = strip_page(body.split("\n"), pno)
            keep, tidied = tidy_page(keep, ROOT / "data" / "docs" / d["file"], pno)
            keep, glog = graph_labels(keep)
            removed += tidied + glog
            out.append(f"=== p.{pno} ===" + "\n".join(keep))
            log += [(d["doc_id"], pno, r, s) for r, s in removed]
        fixed, tlog = fix_tables("".join(out))
        log += [(d["doc_id"], 0, r, x) for r, x in tlog]
        (OUT / f"{d['doc_id']}.txt").write_text(fixed)
    with open(META / "s2_removed.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["doc_id", "page", "rule", "line"])
        w.writerows(log)
    from collections import Counter
    print("지운 줄", len(log), Counter(r for _, _, r, _ in log).most_common())
    print("문서 수", len({x[0] for x in log}), "/", len(list(OUT.glob('*.txt'))))


if __name__ == "__main__":
    main()
