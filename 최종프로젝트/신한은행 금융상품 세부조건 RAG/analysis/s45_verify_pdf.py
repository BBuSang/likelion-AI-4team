"""재추출(text_v2) 결과가 PDF 와 맞는지 다시 확인
1) chars  : 재추출로 바뀐 쪽마다 PDF 쪽 글자와 대조 (s40 check: 빠진 글자 0 · 원문에 없는 낱말 0), 안 바뀐 쪽은 data/text 와 같아야 함
2) cells  : md 표의 각 행이 PDF 에서도 같은 줄(가로 띠)에 있는지 — 글자 대조로는 값이 다른 행·열로 옮겨진 것을 못 잡으므로
            행의 칸마다 PDF 낱말 위치를 찾아, 첫 칸(행 이름)과 세로 위치가 겹치고 왼쪽→오른쪽 순서인 자리가 있으면 통과
            (병합 칸 때문에 높이가 다른 경우를 위해 첫 칸 위아래로 줄 높이 2배까지 허용)
3) numbers: PDF 본문 쪽의 숫자 낱말(금리·금액·기간)이 그 문서의 청크·공통 조항·지운 반복 문구 중 어딘가에 남아 있는지
사용: python analysis/s45_verify_pdf.py [chars|cells|numbers]   (기본: 셋 다) → data/stage/table_v2/verify_*.csv
"""
import collections
import csv
import json
import re
import sys
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent))
import s40_table_extract as s40  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT = DATA / "stage" / "table_v2"
SEP = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")
KEEP = re.compile(r"[0-9A-Za-z가-힣%.]")


def norm(t):
    return "".join(KEEP.findall(t.replace("<br>", " ")))


def docs():
    return [(r["doc_id"], r["title"]) for r in csv.DictReader(open(DATA / "meta" / "documents.csv"))]


def changed_pages():
    for d, t in docs():
        a = s40.split_pages((DATA / "text" / f"{t}.txt").read_text())
        b = s40.split_pages((DATA / "text_v2" / f"{t}.txt").read_text())
        yield d, t, a, b


def chars():
    rows, same, n_changed = [], 0, 0
    for d, t, a, b in changed_pages():
        if set(a) != set(b):
            rows.append({"doc_id": d, "page": "-", "status": "쪽 번호 다름"})
            continue
        doc = None
        for p in sorted(b):
            if a[p] == b[p]:
                same += 1
                continue
            n_changed += 1
            doc = doc or pymupdf.open(DATA / "docs" / f"{t}.pdf")
            c = s40.check(doc[p - 1].get_text("text"), b[p])
            ok = c["missing"] == 0 and c["invented"] == 0
            rows.append({"doc_id": d, "page": p, "status": "통과" if ok else "불통과", **c})
    write("verify_chars.csv", rows)
    cnt = collections.Counter(r["status"] for r in rows)
    print(f"[글자] 바뀐 쪽 {n_changed}: {dict(cnt)} · 안 바뀐 쪽 {same} (원래 글과 같음)")


def tables(md):
    L = md.split("\n")
    for i in range(1, len(L)):
        if SEP.match(L[i]) and L[i - 1].strip().startswith("|"):
            block = [L[i - 1]]
            j = i + 1
            while j < len(L) and L[j].strip().startswith("|"):
                if not SEP.match(L[j]):
                    block.append(L[j])
                j += 1
            yield [[c.strip() for c in r.strip().strip("|").split("|")] for r in block]


class PageIndex:
    """PDF 쪽 낱말을 이어 붙인 글자열 + 글자마다 낱말 상자 → 칸 글이 놓인 자리(상자) 찾기"""

    def __init__(self, page):
        self.s, self.box = [], []
        for w in page.get_text("words"):
            for ch in norm(w[4]):
                self.s.append(ch)
                self.box.append(w[:4])
        self.s = "".join(self.s)
        hs = [b[3] - b[1] for b in self.box] or [10]
        self.h = sorted(hs)[len(hs) // 2]

    def find(self, cell):
        k = norm(cell)[:10]
        if len(k) < 2:
            return None   # 너무 짧은 칸(빈칸·'-'·'○')은 판정에서 뺌
        out, i = [], self.s.find(k)
        while i >= 0:
            bs = self.box[i:i + len(k)]
            out.append((min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)))
            i = self.s.find(k, i + 1)
        return out


def row_ok(ix, row):
    found = [ix.find(c) for c in row]
    if found[0] is None or not found[0]:
        return None if found[0] is None else False
    others = [f for f in found[1:] if f is not None]
    if any(not f for f in others):
        return False
    tol = 2 * ix.h
    for a in found[0]:
        prev_x, ok = a[0], True
        for f in others:
            cand = [b for b in f if b[1] <= a[3] + tol and b[3] >= a[1] - tol and b[0] >= prev_x - 2]
            if not cand:
                ok = False
                break
            prev_x = min(b[0] for b in cand)
        if ok:
            return True
    return False


def cells():
    rows, stat = [], collections.Counter()
    for d, t, a, b in changed_pages():
        doc = None
        for p in sorted(b):
            if a[p] == b[p] or "|" not in b[p]:
                continue
            doc = doc or pymupdf.open(DATA / "docs" / f"{t}.pdf")
            ix = PageIndex(doc[p - 1])
            for ti, tb in enumerate(tables(b[p])):
                for ri, r in enumerate(tb):
                    if sum(1 for c in r if len(norm(c)) >= 2) < 2:
                        stat["판정 안 함(칸 1개 이하)"] += 1
                        continue
                    ok = row_ok(ix, r)
                    k = "판정 안 함(첫 칸 짧음)" if ok is None else "통과" if ok else "확인 필요"
                    stat[k] += 1
                    if k == "확인 필요":
                        rows.append({"doc_id": d, "page": p, "table": ti, "row": ri, "cells": " | ".join(r)[:200]})
    write("verify_cells.csv", rows)
    print(f"[표 칸] 행 {sum(stat.values())}: {dict(stat)} → 확인 필요 목록 data/stage/table_v2/verify_cells.csv")


NUM = re.compile(r"\d[\d,.]*\s*(?:%p|%|원|만원|억원|개월|년|일|배|회|g|bp)?")


def numbers():
    roles = {(r["doc_id"], int(r["page"])): r["role"] for r in csv.DictReader(open(DATA / "meta" / "s3_pages.csv"))}
    have = collections.defaultdict(str)
    for line in open(DATA / "chunks" / "chunks.jsonl"):
        c = json.loads(line)
        have[c["doc_id"]] += norm(c["content"])
    cl = {int(r["clause_id"]): norm(r["content"]) for r in csv.DictReader(open(DATA / "meta" / "common_clause.csv"))}
    for r in csv.DictReader(open(DATA / "meta" / "document_clause.csv")):
        have[r["doc_id"]] += cl.get(int(r["clause_id"]), "")
    gl = "".join(norm(json.loads(x).get("embed_text") or "") for x in open(DATA / "chunks" / "glossary.jsonl"))
    for r in csv.DictReader(open(DATA / "meta" / "s2_removed.csv")):
        have[r["doc_id"]] += norm(r.get("line") or r.get("text") or "")
    rows, stat = [], collections.Counter()
    for d, t, a, b in changed_pages():
        doc = None
        for p in sorted(b):
            if a[p] == b[p] or roles.get((d, p)) != "body":
                continue
            doc = doc or pymupdf.open(DATA / "docs" / f"{t}.pdf")
            toks = {norm(m.group(0)) for m in NUM.finditer(doc[p - 1].get_text("text")) if len(norm(m.group(0))) >= 2}
            miss = sorted(x for x in toks if x not in have[d] and x not in gl)
            stat["쪽"] += 1
            stat["숫자"] += len(toks)
            stat["없음"] += len(miss)
            if miss:
                rows.append({"doc_id": d, "page": p, "missing": " ".join(miss[:20])})
    write("verify_numbers.csv", rows)
    print(f"[숫자] 재추출 본문 쪽 {stat['쪽']} · 숫자 {stat['숫자']}개 중 청크·조항·지운 문구 어디에도 없는 것 {stat['없음']} (쪽 {len(rows)})")


def write(name, rows):
    keys = sorted({k for r in rows for k in r}, key=lambda k: ["doc_id", "page", "status", "table", "row"].index(k) if k in ["doc_id", "page", "status", "table", "row"] else 9)
    with open(OUT / name, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys or ["doc_id"])
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    for step in sys.argv[1:] or ["chars", "cells", "numbers"]:
        {"chars": chars, "cells": cells, "numbers": numbers}[step]()
