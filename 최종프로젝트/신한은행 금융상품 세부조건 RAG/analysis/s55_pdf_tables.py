"""PDF 칸 선으로 표 만들기 (API 없음) — 재추출 때 표로 안 잡혀 줄글로 풀린 작은 표 (원문 대조 s52/표 대조 data/stage/table_audit/pdf_tables.csv)
1) PyMuPDF find_tables 로 칸 좌표를 읽어 행·열 경계를 만들고 칸마다 rowspan·colspan 을 셈 (합쳐진 칸 = 여러 행·열에 걸친 칸 상자)
2) 쪽 글(data/text_v2)에서 그 표 글자(한글·숫자·영문)와 글자가 정확히 같은(순서 무관, 더하거나 빠진 글자 0) 연속된 줄 묶음을 찾아
   md 표로 바꿈 (검색·LLM 글), 병합 칸이 있는 표는 HTML 을 data/display/table_pdf_html.json 에 둠 → s54 가 청크 본문을 그 HTML 로
   못 찾거나 글자가 다르면 바꾸지 않음 (report.csv 에 이유)
대상에서 뺌: 칸 글이 긴 본문 틀(구분/내용, 칸 평균 35자 넘음), 상품설명서 틀(첫 열이 섹션 이름 '가입대상'·'계약기간' 등 — 표로 합치면
      검색 단위인 섹션이 바뀜), 이미 md 표로 들어간 표
칸 글은 PDF 글자 층이 아니라 쪽 글에서 가져옴 (글자 층은 띄어쓰기가 없거나 '200,000,000'이 '200000000 , ,'처럼 꼬인 문서가 있음)
사용: python analysis/s55_pdf_tables.py [apply]   → data/stage/pdf_tables/report.csv (apply 없으면 바꾸지 않고 보고만)
"""
import csv
import json
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent))
import s40_table_extract as s40  # noqa: E402
import s54_md_html as s54  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT = DATA / "stage" / "pdf_tables"
K = re.compile(r"[0-9A-Za-z가-힣]")


def kk(s):
    return "".join(K.findall(unicodedata.normalize("NFC", s or "")))


def cell_text(t):
    """칸 안 PDF 줄바꿈: 글머리(□·※·-·•·①…)로 시작하는 줄만 <br>, 나머지는 이어 씀"""
    lines = [l.strip() for l in (t or "").split("\n") if l.strip()]
    out = ""
    for l in lines:
        if out and re.match(r"^[□■▪•※\-ㆍ·①-⑳*◦○▶☞]|^\(\d+\)|^\d+\)", l):
            out += "<br>" + l
        else:
            out += (" " if out else "") + l
    return out.replace("|", "｜")


def grid(tb):
    """→ (칸 글 2차원, span 2차원[(rs, cs) | None])  — 빈 열·빈 행은 뺌"""
    xs = sorted({round(c[0]) for r in tb.rows for c in r.cells if c})
    cols = []
    for x in xs:
        if not cols or x - cols[-1] > 2:
            cols.append(x)
    rows_y = [r.bbox[1] for r in tb.rows]
    text = tb.extract()
    R, C = len(tb.rows), len(cols)
    g = [["" for _ in range(C)] for _ in range(R)]
    span = [[None for _ in range(C)] for _ in range(R)]
    for ri, row in enumerate(tb.rows):
        for ci, c in enumerate(row.cells):
            if not c:
                continue
            c0 = max(k for k, x in enumerate(cols) if x <= round(c[0]) + 2)
            cs = sum(1 for x in cols if c[0] - 2 <= x < c[2] - 2)
            rs = sum(1 for y in rows_y if c[1] - 2 <= y < c[3] - 2)
            if span[ri][c0] is not None:
                continue
            span[ri][c0] = (max(1, rs), max(1, cs))
            g[ri][c0] = cell_text(text[ri][ci] if ci < len(text[ri]) else "")
    # 덮인 칸 표시 (None 그대로) / 어느 칸에도 안 덮인 자리는 빈 칸
    cover = [[False] * C for _ in range(R)]
    for r in range(R):
        for c in range(C):
            if span[r][c]:
                rs, cs = span[r][c]
                for a in range(r, min(R, r + rs)):
                    for b in range(c, min(C, c + cs)):
                        if (a, b) != (r, c):
                            cover[a][b] = True
    for r in range(R):
        for c in range(C):
            if span[r][c] is None and not cover[r][c]:
                span[r][c] = (1, 1)
    # 빈 열 빼기 (글도 없고 시작 칸도 1칸짜리 빈 칸뿐인 열)
    keep = [c for c in range(C) if any(g[r][c] for r in range(R)) or any(span[r][c] and span[r][c][1] > 1 for r in range(R))]
    if len(keep) < C:
        g = [[row[c] for c in keep] for row in g]
        new = []
        for r in range(R):
            row = []
            for c in keep:
                s = span[r][c]
                if s:
                    row.append((s[0], sum(1 for k in keep if c <= k < c + s[1])))
                else:
                    row.append(None)
            new.append(row)
        span = new
    # 병합이 행 안에서만(colspan) 있고 행마다 글 있는 칸 수가 같으면 → 칸 선 위치가 행마다 조금 어긋나 생긴 빈 열이므로 글 칸만 모아 단순 표로
    if all(sp is None or sp[0] == 1 for row in span for sp in row):
        cnt = {sum(1 for c, sp in zip(row, sr) if sp and c) for row, sr in zip(g, span)}
        if len(cnt) == 1 and cnt.pop() >= 2:
            g = [[c for c, sp in zip(row, sr) if sp and c] for row, sr in zip(g, span)]
            span = [[(1, 1)] * len(g[0]) for _ in g]
    return g, span


def to_md(g, span):
    """md 표 (검색·LLM 글): 합쳐진 칸은 시작 칸에만 글, 덮인 칸은 빈 칸"""
    rows = ["| " + " | ".join(r) + " |" for r in g]
    return [rows[0], "|" + "---|" * len(g[0])] + rows[1:]


def text_cells(g, seg):
    """칸 글을 쪽 글(seg: 찾은 줄 묶음, 띄어쓰기·기호가 정리된 글)에서 가져옴 — PDF 글자 층은 띄어쓰기가 없거나 숫자 기호 순서가 꼬인 문서가 있음
    칸마다 글자(한글·숫자·영문)가 쪽 글에 이어서 나오는 자리를 찾아 그 구간을 그대로. 못 찾으면 None"""
    S = seg
    idx = [i for i, ch in enumerate(S) if K.match(ch)]
    ks = "".join(S[i] for i in idx)
    used, out = [], []
    for row in g:
        o = []
        for c in row:
            t = kk(c)
            if not t:
                o.append("")
                continue
            pos = -1
            st = 0
            while True:
                pos = ks.find(t, st)
                if pos < 0 or not any(a <= pos < b for a, b in used):
                    break
                st = pos + 1
            if pos < 0:
                return None
            used.append((pos, pos + len(t)))
            a, b = idx[pos], idx[pos + len(t) - 1] + 1
            while b < len(S) and S[b] in ")%）.」』”’" :
                b += 1
            while a > 0 and S[a - 1] in "(（「『“‘□■※▪•ㆍ-":
                a -= 1
            piece = S[a:b]
            piece = re.sub(r"\s*\n\s*(?=[□■▪•※\-ㆍ·①-⑳*◦○▶☞])", "<br>", piece)
            o.append(re.sub(r"\s*\n\s*", " ", piece).replace("|", "｜").strip())
        out.append(o)
    return out


def find_span(lines, target):
    """쪽 글 줄들에서 글자 구성이 target 과 같은 연속 줄 묶음 (a, b)"""
    tc, n = Counter(target), len(target)
    ks = [kk(l) for l in lines]
    for a in range(len(lines)):
        if not ks[a] or ks[a][0] not in tc:
            continue
        acc = Counter()
        for b in range(a, len(lines)):
            acc.update(ks[b])
            tot = sum(acc.values())
            if tot > n:
                break
            if tot == n:
                if acc == tc:
                    return a, b + 1
                break
    return None


# 눈 대조로 뺀 표: 안내 문구가 표에 섞임(D180), PDF 줄이 행으로 잘려 칸 글이 나뉨(D197)
SKIP = {("D180", 1), ("D197", 2)}
LABELS = {s54.norm(v) for r in csv.DictReader(open(DATA / "meta" / "row_labels.csv")) for v in r["variants"].replace("+", "|").split("|")}


def candidates():
    rows = list(csv.DictReader(open(DATA / "stage" / "table_audit" / "pdf_tables.csv")))
    return sorted({(r["doc_id"], int(r["page"])) for r in rows if r["kind"] == "작은 표가 줄글로 풀림"})


def main(apply=False):
    T = {r["doc_id"]: r for r in csv.DictReader(open(DATA / "meta" / "documents.csv"))}
    OUT.mkdir(parents=True, exist_ok=True)
    hp = DATA / "display" / "table_pdf_html.json"
    html = json.load(open(hp)) if hp.exists() else {}
    rep, by_doc = [], {}
    for d, p in candidates():
        tf = DATA / "text_v2" / f"{T[d]['title']}.txt"
        pages = by_doc.setdefault(d, (tf, s40.split_pages(tf.read_text())))[1]
        pg = pymupdf.open(DATA / "docs" / T[d]["file"])[p - 1]
        for ti, tb in enumerate(pg.find_tables().tables):
            if tb.row_count < 2:
                continue
            g, span = grid(tb)
            cells = [c for r in g for c in r if c]
            if len(g[0]) < 2 or len(cells) < 4:
                continue
            avg = sum(len(kk(c)) for c in cells) / len(cells)
            row = {"doc_id": d, "page": p, "t": ti, "size": f"{len(g)}x{len(g[0])}", "merged": int(any(s is None for r in span for s in r)),
                   "first": " / ".join(g[0])[:60]}
            if re.sub(r"\s", "", g[0][0]) in ("구분",) and re.sub(r"\s", "", g[0][-1]) == "내용":
                rep.append({**row, "status": "섹션 틀(뺌)"})     # 상품설명서 '구분 | 내용' 틀
                continue
            if (d, p) in SKIP:
                rep.append({**row, "status": "눈 대조로 뺌"})
                continue
            first_col = [s54.norm(r[0]) for r in g[1:] if r and r[0]]
            if sum(1 for x in first_col if x in LABELS) >= 2 or (len(g) >= 4 and not any(g[0][1:]) ):
                rep.append({**row, "status": "섹션 틀(뺌)"})
                continue
            if avg > 35:
                rep.append({**row, "status": "본문 틀(뺌)"})
                continue
            if p not in pages:
                rep.append({**row, "status": "쪽 없음"})
                continue
            lines = pages[p].split("\n")
            if any(l.strip().startswith("|") for l in lines) and all(c in "".join(kk(l) for l in lines if l.strip().startswith("|")) for c in [kk(x) for x in cells[:3]]):
                rep.append({**row, "status": "이미 md 표"})
                continue
            hit = find_span(lines, "".join(kk(c) for c in cells))
            if not hit:
                rep.append({**row, "status": "쪽 글에서 못 찾음"})
                continue
            g2 = text_cells(g, "\n".join(lines[hit[0]:hit[1]]))
            if g2 is None:
                rep.append({**row, "status": "칸 글을 쪽 글에서 못 찾음"})
                continue
            g = g2
            md = to_md(g, span)
            rep.append({**row, "status": "바꿈", "lines": hit[1] - hit[0]})
            if apply:
                a, b = hit
                pages[p] = "\n".join(lines[:a] + [""] + md + [""] + lines[b:])
                h = s54.render(g, span, 1)[0]
                if row["merged"]:
                    html.setdefault(d, []).append([s54.norm("".join(md)), h])
    if apply:
        for d, (tf, pages) in by_doc.items():
            tf.write_text("".join(f"\n\n=== p.{n} ===\n{t}" for n, t in sorted(pages.items())))
        json.dump(html, open(hp, "w"), ensure_ascii=False)
    with open(OUT / "report.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["doc_id", "page", "t", "size", "merged", "first", "status", "lines"])
        w.writeheader()
        w.writerows(rep)
    print(Counter(r["status"] for r in rep), "· 바꾼 표 중 병합 칸", sum(1 for r in rep if r["status"] == "바꿈" and r["merged"]))


if __name__ == "__main__":
    main(apply=sys.argv[1:] == ["apply"])
