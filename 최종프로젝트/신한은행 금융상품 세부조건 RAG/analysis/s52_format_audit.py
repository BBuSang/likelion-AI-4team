"""근거 문서 형식 점검 — 청크(근거 화면에 나오는 글)에서 형식이 깨지거나 이상한 곳을 규칙으로 찾음 (LLM 없음, 데이터는 안 바꿈)
등급
  깨짐     : 화면에서 깨져 보이거나 글이 틀어진 것 → 고칠 대상
  띄어쓰기 : 낱말이 붙거나 떨어진 것 (원문이 원래 붙여 쓴 이름도 섞여 있어 확인 필요)
  원문꼴   : PDF 서식 그대로라 이상해 보이는 것 (글자마다 띄운 제목, 빈칸 서식 등) → 참고만
출력: data/stage/format_audit/issues.json (청크별 유형·예시, 보기 페이지 s51 이 읽음), report.csv (유형·청크·예시)
사용: python analysis/s52_format_audit.py
"""
import csv
import json
import re
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT = DATA / "stage" / "format_audit"

# 유형: (등급, 설명)
KINDS = {
    "nul_space": ("깨짐", "공백이 NUL 문자로 저장돼 s2 에서 지워져 낱말이 붙음"),
    "pua": ("깨짐", "글꼴 전용 문자(체크박스·글머리 기호) — 화면에 깨진 기호"),
    "vertical": ("깨짐", "세로 글이 한 글자씩 줄로 끊김"),
    "table_sep_body": ("깨짐", "표 중간에 구분선(---) 행 — 화면에 '---' 줄"),
    "table_cols": ("깨짐", "표 줄마다 칸 수가 다름 (두 표가 붙었거나 칸이 밀림)"),
    "pipe_no_table": ("깨짐", "머리글 없는 표 줄 — 화면에 '|' 그대로"),
    "br_text": ("깨짐", "표 밖 글에 <br> 이 그대로"),
    "heading_long": ("깨짐", "md 제목(#) 줄에 본문까지 들어감 — 문단 전체가 큰 제목"),
    "dup_line": ("깨짐", "같은 줄이 이어서 반복 (s2 가 겹쳐 그린 글은 지움 — 남은 것은 원문이 두 번 쓴 곳일 수 있음)"),
    "hr_line": ("깨짐", "긴 구분선 줄"),
    "start_mid": ("깨짐", "청크가 문장 중간에서 시작"),
    "form_code": ("깨짐", "쪽 번호·서식 번호가 본문에 남음"),
    "section_body": ("깨짐", "섹션 제목에 본문 문장이 섞임"),
    "glue12": ("띄어쓰기", "한글 12자+ 붙음 (원문이 붙여 쓴 이름이 많음)"),
    "particle_split": ("띄어쓰기", "조사가 떨어짐 ('받 을', '서비스 를')"),
    "line_split_word": ("띄어쓰기", "줄이 바뀐 자리에서 낱말이 끊김 ('부담\\n합니다')"),
    "letter_spaced": ("원문꼴", "글자마다 띄운 제목 ('대 출 과 목')"),
    "jo_space": ("원문꼴", "'제1 조'처럼 조 번호 띄움"),
    "many_spaces": ("원문꼴", "빈칸 서식의 긴 공백"),
    "table_empty": ("원문꼴", "거의 빈 표 (서명란 등)"),
    "short": ("원문꼴", "40자 미만 청크"),
}

ROW = re.compile(r"^\s*\|.*\|\s*$")
SEP = re.compile(r"^\s*\|(\s*:?-{2,}:?\s*\|)+\s*$")
SIMPLE = {
    "pua": re.compile(r".{0,12}[-].{0,12}"),
    "vertical": re.compile(r"(?:^|\n)(?:[가-힣]\n){2,}[가-힣](?=\n|$)"),
    "hr_line": re.compile(r"^\s*(?:-{10,}|\*{10,}|_{10,})\s*$", re.M),
    "form_code": re.compile(r"^.*(?:\d-\d{3}-\d{4}\s*\(|NCR용지|중질지).*$|^\s*\(\d{1,2}-\d{1,2}\)\s*$|^\s*(?:은\s*행|고\s*객)\s*용\s*$", re.M),
    "glue12": re.compile(r"\S*[가-힣]{12,}\S*"),
    # 은(銀) 거래 문서의 '은 매매기준율'·'은 매입' 은 조사가 아님
    "particle_split": re.compile(r"\S*[가-힣] (?:은|는|을|를)(?=[\s,.)]|$)(?! ?(?:매매|매입|매도|가격|실버|시세))"),
    "line_split_word": re.compile(r"\S*[가-힣]\n(?:니다|습니다|합니다|으로|에서|하여|하였|되어|되었)\S*"),   # 낱말 첫머리가 될 수 없는 꼴로 시작하는 줄만
    "letter_spaced": re.compile(r"(?<![가-힣])(?:[가-힣] ){3,}[가-힣](?![가-힣])"),
    "jo_space": re.compile(r"제\s?\d+\s조"),
    "many_spaces": re.compile(r".{0,8} {12,}.{0,8}"),
    "start_mid": re.compile(r"^\s*(?:니다|습니다|[,.)]|으로|에서|하여|[을를은는] )\S*"),   # '다.' 는 가·나·다 목록 번호라 뺌
}


def tables(lines):
    """md 표: (시작 줄, 줄 목록) — 머리글 줄 + 구분선 + 이어지는 '|' 줄"""
    out, i = [], 0
    while i < len(lines):
        if ROW.match(lines[i]) and i + 1 < len(lines) and SEP.match(lines[i + 1]):
            j = i + 2
            while j < len(lines) and ROW.match(lines[j]):
                j += 1
            out.append((i, lines[i:j]))
            i = j
        else:
            i += 1
    return out


def ncol(l):
    return len(l.strip()[1:-1].split("|"))   # 앞뒤 '|' 하나씩만 뗌 (빈 칸 '|||○||' 유지)


def nul_words():
    """text_v2 에 NUL(공백 대신)이 있는 문서: NUL 자리 앞뒤 낱말을 붙인 꼴 (s2 가 NUL 을 지워 이렇게 붙음)"""
    T = {r["doc_id"]: r["title"] for r in csv.DictReader(open(DATA / "meta" / "documents.csv"))}
    out = {}
    for d, t in T.items():
        p = DATA / "text_v2" / f"{t}.txt"
        if not p.exists():
            continue
        s = p.read_text()
        if "\x00" in s:
            ws = {a + b for a, b in re.findall(r"(\S+)\x00+(\S+)", s) if re.search(r"[가-힣0-9]", a + b)}
            out[d] = {w.replace("\x00", "") for w in ws if len(w.replace("\x00", "")) >= 3}
    return out


def audit(c, nul):
    t, hits = c["embed_text"].split("\n", 1)[-1], defaultdict(list)   # 표는 content 에선 HTML(s54) — 형식 점검은 md 글로
    lines = t.split("\n")
    for k, r in SIMPLE.items():
        for m in r.finditer(t):
            hits[k].append(m.group(0).strip("\n")[:80])
    if c["doc_id"] in nul:
        hits["nul_space"] += sorted(w for w in nul[c["doc_id"]] if w in t)[:20]
    intable = set()
    for i, rows in tables(lines):
        intable.update(range(i, i + len(rows)))
        n0 = ncol(rows[0])
        for r in rows[2:]:
            if SEP.match(r):
                hits["table_sep_body"].append(r[:40])
            elif ncol(r) != n0:
                hits["table_cols"].append(f"{n0}칸 표에 {ncol(r)}칸: {r[:70]}")
        cells = [x.strip() for r in rows[2:] for x in r.strip()[1:-1].split("|")]
        if rows[2:] and sum(1 for x in cells if x) <= len(cells) // 4:
            hits["table_empty"].append(rows[0][:60])
    for k, l in enumerate(lines):
        if k in intable:
            continue
        if l.count("|") >= 2 and not re.search(r"https?://", l):
            hits["pipe_no_table"].append(l[:80])
        if re.search(r"<br\s*/?>", l, re.I):
            hits["br_text"].append(l[:80])
        h = re.match(r"^\s*#{1,6}\s+(.*)$", l)
        if h and len(h.group(1)) > 50:
            hits["heading_long"].append(l[:80])
        if k and l.strip() and l == lines[k - 1] and len(re.findall(r"[가-힣]", l)) >= 4:   # 빈칸 서식 줄 반복은 뺌
            hits["dup_line"].append(l[:60])
    if any(len(p.strip()) > 70 for p in re.split(r" · | > ", c["section"])):
        hits["section_body"].append(c["section"][:100])
    if len(t.strip()) < 40:
        hits["short"].append(t.strip()[:60])
    return {k: v for k, v in hits.items() if v}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    nul = nul_words()
    chunks = [json.loads(l) for l in open(DATA / "chunks" / "chunks.jsonl")]
    issues, rows = {}, []
    for c in chunks:
        h = audit(c, nul)
        if h:
            issues[c["chunk_key"]] = h
            for k, ex in h.items():
                rows.append({"grade": KINDS[k][0], "kind": k, "chunk_key": c["chunk_key"], "doc_id": c["doc_id"], "page": c["page"],
                             "n": len(ex), "example": " ‖ ".join(ex[:3])})
    json.dump({"kinds": KINDS, "issues": issues}, open(OUT / "issues.json", "w"), ensure_ascii=False, indent=0)
    order = list(KINDS)
    rows.sort(key=lambda r: (order.index(r["kind"]), r["chunk_key"]))
    with open(OUT / "report.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["grade", "kind", "chunk_key", "doc_id", "page", "n", "example"])
        w.writeheader()
        w.writerows(rows)
    print(f"청크 {len(chunks)} 중 표시된 청크 {len(issues)}")
    for k, (g, desc) in KINDS.items():
        rs = [r for r in rows if r["kind"] == k]
        if rs:
            print(f"  [{g}] {k:16} 청크 {len(rs):4} · 문서 {len({r['doc_id'] for r in rs}):3} · 곳 {sum(r['n'] for r in rs):5}  {desc}")


if __name__ == "__main__":
    main()
