"""md 표 → HTML 표 (근거 화면·LLM 에 넘기는 청크 본문용) — 검색용 글(embed_text)은 md 그대로 (s10)
순서
  1) 화면용 HTML(s46, PDF 대조 통과·병합 칸 포함)이 있는 표는 그 HTML
  2) 수동 병합 지정(data/display/table_spans_manual.json, PDF 쪽 그림을 보고 정한 rowspan·colspan / 병합 없음)이 있으면 그것
  3) 나머지는 md 칸 그대로 HTML 로 + 병합 칸 추정
     - 앞쪽 구분 열(맨 왼쪽부터 이어지는 '이름' 열)에서 위 칸과 같은 글이 반복되거나 빈 칸이고 그 행 오른쪽에 내용이 있으면 위 칸에 rowspan
       (재추출이 병합 칸을 행마다 되풀이하거나 빈 칸으로 둔 것 — D042 '7)순위', D085 '기한의 이익 상실 전')
     - 머리글에서 칸 다음이 빈 칸이면(또는 같은 글이 반복되면) colspan ('구분 | 금리우대 항목 |  |' · '구분 | 구분 | 우대율')
     - 서식(서명란 등) 빈 칸은 그 행 오른쪽에 내용이 없어 병합하지 않음
사용: from s54_md_html import md_to_html, convert_text
      python analysis/s54_md_html.py   # 표 목록 data/stage/table_html/tables.csv + 화면용 표 목록 data/display/html_tables_all.json
"""
import html as _html
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
ROW = re.compile(r"^\s*\|.*\|\s*$")
SEP = re.compile(r"^\s*\|(\s*:?-{2,}:?\s*\|)+\s*$")
KEEP = re.compile(r"[0-9A-Za-z가-힣%.]")


def norm(t):
    return "".join(KEEP.findall(t.replace("<br>", " ")))


def cells(row):
    return [c.strip() for c in row.strip()[1:-1].split("|")]


def esc(c):
    """칸 글 → HTML (줄바꿈 <br> 만 살리고 나머지는 이스케이프)"""
    parts = re.split(r"<br\s*/?>", c, flags=re.I)
    return "<br>".join(_html.escape(p, quote=False) for p in parts)


def label_like(t):
    return bool(t) and len(norm(t)) <= 30 and not re.fullmatch(r"[\d.,%\s연원만억천~\-()]+", t)


def has_word(t):
    return bool(re.search(r"[가-힣A-Za-z]", t or ""))


def grid_spans(rows):
    """rows(머리글 포함 2차원) → (칸 글, 칸마다 (rowspan, colspan) 또는 None(앞 칸에 합쳐짐))"""
    R, C = len(rows), max(len(r) for r in rows)
    g = [r + [""] * (C - len(r)) for r in rows]
    span = [[(1, 1) for _ in range(C)] for _ in range(R)]
    # 머리글 colspan: 빈 칸(또는 같은 이름 반복)이 이어지고, 그 열들에 본문 글이 있을 때
    c = 0
    while c < C:
        j = c + 1
        while j < C and g[0][c] and (g[0][j] == "" or (g[0][j] == g[0][c] and has_word(g[0][c]))):
            j += 1
        if j - c > 1 and any(g[r][k] for r in range(1, R) for k in range(c + 1, j)):
            span[0][c] = (1, j - c)
            for k in range(c + 1, j):
                span[0][k] = None
        c = j
    # 머리글 첫 칸과 본문 첫 칸이 같은 글이면 머리글부터 rowspan (D035 '납입 주기에 따른 …')
    r = 1
    while r < R and g[r][0] == g[0][0] and has_word(g[0][0]):
        r += 1
    if r > 1 and span[0][0] == (1, 1):
        span[0][0] = (r, 1)
        for k in range(1, r):
            span[k][0] = None
    # 본문 앞쪽 구분 열 rowspan: 아래 칸이 빈 칸이거나 같은 글이고 그 행 오른쪽에 내용이 있을 때
    # (둘째 열부터는 왼쪽 칸도 위 칸에 합쳐진 행 안에서만 — 다른 묶음으로 넘어가지 않게)
    lead = 0
    while lead < C - 1 and all(not g[r][lead] or label_like(g[r][lead]) for r in range(1, R)):
        lead += 1
    lead = max(1, min(lead, 2))
    for c in range(lead):
        r = 1
        while r < R:
            if span[r][c] is None or not has_word(g[r][c]):
                r += 1
                continue
            j = r + 1
            while j < R and span[j][c] is not None and (g[j][c] == "" or g[j][c] == g[r][c]) \
                    and any(g[j][k] for k in range(c + 1, C)) and (c == 0 or span[j][c - 1] is None):
                j += 1
            if j - r > 1:
                span[r][c] = (j - r, 1)
                for k in range(r + 1, j):
                    span[k][c] = None
            r = j
    # 본문 행 끝의 빈 칸: 머리글이 그 열까지 한 칸으로 합쳐 있으면(머리글 colspan 안) 마지막 내용 칸을 늘림
    head_of = {}
    for c in range(C):
        if span[0][c] is not None:
            for k in range(c, c + span[0][c][1]):
                head_of[k] = c
    # 본문 행 가운데 빈 칸: 같은 머리글(colspan) 아래에서 빈 칸 다음 칸에 내용이 있으면 그 내용을 빈 칸부터 두 칸에 ('2순위 |  | 1순위에 해당되지 …')
    for r in range(1, R):
        for k in range(C - 1):
            if not g[r][k] and span[r][k] == (1, 1) and g[r][k + 1] and span[r][k + 1] == (1, 1) \
                    and k in head_of and head_of.get(k) == head_of.get(k + 1) and span[0][head_of[k]][1] > 1:
                g[r][k], g[r][k + 1] = g[r][k + 1], ""
                span[r][k], span[r][k + 1] = (1, 2), None
    for r in range(1, R):
        last = max((k for k in range(C) if g[r][k] and span[r][k] is not None), default=None)
        if last is None or last == C - 1 or span[r][last] is None:
            continue
        k = last + 1
        while k < C and not g[r][k] and span[r][k] == (1, 1) and head_of.get(k) == head_of.get(last):
            k += 1
        if k - last > 1:
            span[r][last] = (span[r][last][0], k - last)
            for x in range(last + 1, k):
                span[r][x] = None
    return g, span


def layout(lines, spec=None):
    """md 표 줄 → (칸 글 g, 병합 span, 머리글 있음). spec(수동): {"drop_head": bool, "plain": bool, "spans": {"r,c": [rs, cs]}}
    빈 머리글 행('| | | |')은 빼고 첫 행부터 본문으로 (재추출이 머리글 없는 표에 빈 머리글을 붙인 것)"""
    rows = [cells(lines[0])] + [cells(l) for l in lines[2:] if not SEP.match(l)]
    head = 1
    if not any(rows[0]) or (spec and spec.get("drop_head")):
        rows, head = rows[1:], 0
    if spec:
        R, C = len(rows), max(len(r) for r in rows)
        g = [r + [""] * (C - len(r)) for r in rows]
        span = [[(1, 1) for _ in range(C)] for _ in range(R)]
        for rc, (rs, cs) in (spec.get("spans") or {}).items():
            r, c = map(int, rc.split(","))
            covered = [(r + a, c + b) for a in range(rs) for b in range(cs) if (a, b) != (0, 0)]
            g[r][c] = "<br>".join(x for x in [g[r][c]] + [g[a][b] for a, b in covered if g[a][b] and g[a][b] != g[r][c]] if x)
            span[r][c] = (rs, cs)
            for a, b in covered:
                span[a][b] = None
    elif head:
        g, span = grid_spans(rows)
    else:
        g, span = grid_spans([[""] * max(len(r) for r in rows)] + rows)
        g, span = g[1:], span[1:]
    return g, span, head


def render(g, span, head):
    out = []
    for r, row in enumerate(g):
        tds = []
        for c, t in enumerate(row):
            s = span[r][c]
            if s is None:
                continue
            tag = "th" if r == 0 and head else "td"
            attr = (f' rowspan="{s[0]}"' if s[0] > 1 else "") + (f' colspan="{s[1]}"' if s[1] > 1 else "")
            tds.append(f"<{tag}{attr}>{esc(t)}</{tag}>")
        out.append("<tr>" + "".join(tds) + "</tr>")
    return "<table>" + "".join(out) + "</table>", any(s is None for row in span for s in row)


def md_to_html(lines, spec=None):
    return render(*layout(lines, spec))


def piece_html(md, full):
    """청크 조각의 표(머리글 + 원래 표의 연속된 일부 행)를 원래 표 전체의 병합 구성에서 잘라 냄
    full: 같은 문서의 원래 표들 [(md 줄, g, span, head)]. 못 찾으면 None"""
    prow = [l for l in md[2:] if not SEP.match(l)]
    for fmd, g, span, head in full:
        frow = [l for l in fmd[2:] if not SEP.match(l)]
        if fmd[0] != md[0] or not prow or len(prow) >= len(frow):
            continue
        for st in range(len(frow) - len(prow) + 1):
            if frow[st:st + len(prow)] == prow:
                off = head                                   # g 의 본문 시작 행
                rows = ([0] if head else []) + list(range(off + st, off + st + len(prow)))
                g2 = [list(g[r]) for r in rows]
                sp = [list(span[r]) for r in rows]
                for i, r in enumerate(rows):
                    for c in range(len(g[0])):
                        s = span[r][c]
                        if s is not None and s[0] > 1:          # 조각 밖으로 넘치는 rowspan 은 자름
                            last = max(k for k, rr in enumerate(rows) if rr < r + s[0]) if i < len(rows) else i
                            sp[i][c] = (last - i + 1, s[1])
                        if s is None and (i == (1 if head else 0)) and r > (0 if not head else 0):
                            a = r                                # 조각 첫 행이 위 칸에 합쳐진 칸이면 위 칸 글을 가져와 새 시작
                            while a >= 0 and span[a][c] is None:
                                a -= 1
                            if a >= 0 and a not in rows[:i]:
                                rs, cs = span[a][c]
                                g2[i][c] = g[a][c]
                                sp[i][c] = (min(a + rs, rows[-1] + 1) - r, cs)
                                for k in range(c + 1, c + cs):
                                    sp[i][k] = None
                return render(g2, sp, head)[0]
    return None


def _manual():
    """data/display/table_spans_manual.json: [{doc_id, head(md 첫 줄 앞부분), note, spec}] → {표 글자열 열쇠: spec}
    PDF 쪽 그림을 보고 정한 병합 칸 (자동 추정이 틀리거나 못 잡는 서식 표)"""
    p = DATA / "display" / "table_spans_manual.json"
    if not p.exists():
        return {}
    import glob
    want = json.load(open(p))
    out = {}
    for f in sorted(glob.glob(str(DATA / "sections" / "*.jsonl"))):
        for l in open(f):
            s = json.loads(l)
            L = s["text"].split("\n")
            for i in range(len(L) - 1):
                if ROW.match(L[i]) and SEP.match(L[i + 1]):
                    for w in want:
                        if w["doc_id"] == s["doc_id"] and L[i].strip().startswith(w["head"]) and w.get("seq", s["seq"]) == s["seq"]:
                            j = i + 2
                            while j < len(L) and ROW.match(L[j]) and not SEP.match(L[j]):
                                j += 1
                            if w.get("rows", j - i - 1) == j - i - 1:     # 같은 머리글의 다른 표(행 수가 다른)는 빼기
                                out[(s["doc_id"], norm("".join(L[i:j])), j - i)] = w["spec"]   # 문서마다 (글자가 같은 서식 표가 다른 문서에도 — D062·D066 자서확인란), 줄 수도
    return out


MANUAL = {}


def load_known(doc_id):
    """(글자열 열쇠, HTML) — 수동 HTML 먼저, 그다음 s46 화면용 HTML"""
    out = []
    for f in ("table_html_manual.json", "html_tables.json"):
        p = DATA / "display" / f
        if p.exists():
            out += [tuple(x) for x in json.load(open(p)).get(doc_id, [])]
    return out


def init():
    FULL.clear()
    MANUAL.clear()
    MANUAL.update(_manual())


FULL = {}


def full_tables(doc_id):
    """문서의 섹션 글 속 원래 md 표 전체 → [(md 줄, g, span, head)] (수동 지정·자동 추정 병합으로)"""
    if doc_id not in FULL:
        out = []
        p = DATA / "sections" / f"{doc_id}.jsonl"
        for l in (open(p) if p.exists() else []):
            L = json.loads(l)["text"].split("\n")
            i = 0
            while i < len(L):
                if ROW.match(L[i]) and i + 1 < len(L) and SEP.match(L[i + 1]):
                    j = i + 2
                    while j < len(L) and ROW.match(L[j]) and not SEP.match(L[j]):
                        j += 1
                    md = L[i:j]
                    out.append((md, *layout(md, MANUAL.get((doc_id, norm("".join(md)), j - i)))))
                    i = j
                else:
                    i += 1
        FULL[doc_id] = out
    return FULL[doc_id]


def covers(h, md):
    """HTML 표에 md 표의 칸 글이 모두 들어 있나 (화면용 HTML 중 비전 모델이 칸을 빠뜨린 것 거르기 — D062 서명란 '은행용 / 성 명')"""
    body = norm(re.sub(r"<[^>]+>", " ", h))
    # 칸 글을 낱말로 나눠 봄 — md 는 두 줄 머리글을 한 칸에 이어 쓰기도 함('중도환매가능 비용발생' = HTML 의 '중도환매가능'·'비용발생')
    return all(norm(w) in body for l in md if not SEP.match(l) for c in cells(l) for w in re.split(r"\s+|<br>", c) if norm(w))


def convert_text(text, doc_id, known=None):
    """글 속 md 표를 모두 HTML 한 줄로. 반환 (글, [(md 줄들, html, 출처)])
    청크 조각에 표 일부만 있으면(긴 표를 나눈 것) 원래 표 전체의 병합 구성을 잘라 씀 (출처 'piece')"""
    known = load_known(doc_id) if known is None else known
    L, out, log, i = text.split("\n"), [], [], 0
    while i < len(L):
        if ROW.match(L[i]) and i + 1 < len(L) and SEP.match(L[i + 1]):
            j = i + 2
            while j < len(L) and ROW.match(L[j]) and not SEP.match(L[j]):
                j += 1
            md = L[i:j]
            key = norm("".join(md))
            spec = MANUAL.get((doc_id, key, j - i))
            h = None if spec else next((x for k, x in known if k == key and covers(x, md)), None)
            src = "manual" if spec else "known"
            if h is None and not spec:
                h = piece_html(md, full_tables(doc_id))
                src = "piece" if h else src
            if h is None:
                h, merged = md_to_html(md, spec)
                src = src if spec else ("spans" if merged else "plain")
            out.append(h)
            log.append((md, h, src))
            i = j
        else:
            out.append(L[i])
            i += 1
    return "\n".join(out), log


def main():
    import csv
    import glob
    init()
    rows = []
    for f in sorted(glob.glob(str(DATA / "sections" / "*.jsonl"))):
        for l in open(f):
            s = json.loads(l)
            _, log = convert_text(s["text"], s["doc_id"])
            for md, h, src in log:
                rows.append({"doc_id": s["doc_id"], "seq": s["seq"], "page": s["page_start"], "src": src,
                             "rows": len(md) - 1, "md_head": md[0][:80], "html": h, "md": md})
    out = DATA / "stage" / "table_html"
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "tables.csv", "w", newline="") as fp:
        w = csv.DictWriter(fp, fieldnames=[k for k in rows[0] if k != "md"], extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    from collections import Counter
    print("md 표", len(rows), Counter(r["src"] for r in rows))
    # 화면용 표 목록: s46 목록(md 표·'항목 줄 + 내용 줄' 2열 표) + 나머지 md 표 전부 → html_tables_all.json
    allt = {d: [list(x) for x in v] for d, v in json.load(open(DATA / "display" / "html_tables.json")).items()}
    for r in rows:
        key = norm("\n".join(r["md"]))
        lst = allt.setdefault(r["doc_id"], [])
        if r["src"] != "known" and all(k != key for k, _ in lst):
            lst.append([key, r["html"]])
        elif r["src"] == "manual":
            for x in lst:
                if x[0] == key:
                    x[1] = r["html"]
    json.dump(allt, open(DATA / "display" / "html_tables_all.json", "w"), ensure_ascii=False)
    print("화면용 표", sum(len(v) for v in allt.values()))


if __name__ == "__main__":
    main()
