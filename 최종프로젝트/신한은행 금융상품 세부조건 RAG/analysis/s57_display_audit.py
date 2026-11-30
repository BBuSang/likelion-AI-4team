"""근거 화면 글(display) ↔ 원문 PDF 대조 — PDF 표(PyMuPDF find_tables, 본문 쪽, 2×2 이상)가 화면에서 표로 보이는지
칸 글(한글·숫자·영문)이 그 문서 화면 글의 HTML 표 안에 있으면 '표로 보임', 정형 문구(공통 조항으로 따로 보이는 섹션)에 있으면 따로 셈
출력: data/stage/display/pdf_table_cover.csv
사용: python analysis/s57_display_audit.py [화면글.json]
"""
import collections
import csv
import glob
import html
import json
import re
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pdf_cache  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
K = re.compile(r"[0-9A-Za-z가-힣]")


def k(s):
    return "".join(K.findall(unicodedata.normalize("NFC", s or "")))


def main():
    docs = {r["doc_id"]: r for r in csv.DictReader(open(DATA / "meta" / "documents.csv"))}
    role = {(r["doc_id"], int(r["page"])): r["role"] for r in csv.DictReader(open(DATA / "meta" / "s3_pages.csv"))}
    tab, plain, seen = collections.defaultdict(str), collections.defaultdict(str), set()
    if len(sys.argv) > 1:                                 # 다시 만든 화면 글 {doc|seqs: display} 로 점검 (s10 build 전)
        items = [(k.split("|")[0], v) for k, v in json.load(open(sys.argv[1])).items()]
    else:
        items = []
        for l in open(DATA / "chunks" / "chunks.jsonl"):
            c = json.loads(l)
            g = (c["doc_id"], tuple(c["section_seqs"]))
            if g not in seen:
                seen.add(g)
                items.append((c["doc_id"], c["display"]))
    for doc, disp in items:
        c = {"doc_id": doc}
        body = disp.split("\n", 1)[-1]
        for t in re.findall(r"<table>.*?</table>(?=\n|$)", body):
            tab[c["doc_id"]] += "|" + k(html.unescape(re.sub(r"<[^>]+>", " ", t)))
        plain[c["doc_id"]] += "|" + k(html.unescape(re.sub(r"<table>.*?</table>(?=\n|$)", " ", body)))
    bp = collections.defaultdict(str)
    for f in glob.glob(str(DATA / "sections" / "*.jsonl")):
        for l in open(f):
            s = json.loads(l)
            if s["is_boilerplate"]:
                bp[s["doc_id"]] += "|" + k(s["text"])
    rows, res = [], collections.Counter()
    for d, r in docs.items():
        f = DATA / "docs" / r["file"]
        for pn in range(1, pdf_cache.page_count(f) + 1):
            if role.get((d, pn)) != "body":
                continue
            for ti, tb in enumerate(pdf_cache.tables(f, pn)):     # find_tables 는 캐시 (s55·s56 과 같이 씀)
                ex = tb["extract"]
                raw = [c for row in ex for c in row if c and k(c)]
                cells = [k(c) for c in raw]
                if len(cells) < 4 or tb["row_count"] < 2 or tb["col_count"] < 2:
                    continue
                n = len(cells)

                def inside(c, T):
                    """칸 글이 T 안에 있음 — 칸 안에 작은 표가 든 칸('기본이자율 | 가입기간 1개월이상 …')은 PDF 줄마다 (글자 순서가 표 칸 순서와 달라서)"""
                    if k(c) in T:
                        return True
                    parts = [k(x) for x in c.split("\n") if len(k(x)) >= 2]
                    if len(parts) >= 2 and sum(1 for x in parts if x in T) >= 0.8 * len(parts):
                        return True
                    words = [k(x) for x in c.split() if len(k(x)) >= 2]    # 작은 표의 PDF 줄은 여러 칸에 걸침 → 낱말마다
                    return len(parts) >= 3 and len(words) >= 6 and sum(1 for x in words if x in T) >= 0.9 * len(words)
                it = sum(1 for c in raw if inside(c, tab[d]))
                ib = sum(1 for c in raw if not inside(c, tab[d]) and inside(c, bp[d]))
                kind = "표로 보임" if it >= 0.8 * n else "표 + 정형 문구" if it + ib >= 0.8 * n else "일부 표" if it >= 0.3 * n else "표 아님"
                res[kind] += 1
                rows.append({"doc_id": d, "page": pn, "t": ti, "size": f"{tb['row_count']}x{tb['col_count']}", "cells": n, "in_table": it,
                             "in_boiler": ib, "kind": kind, "first": " / ".join((x or "").replace("\n", " ")[:14] for x in ex[0])[:70]})
    (DATA / "stage" / "display").mkdir(parents=True, exist_ok=True)
    with open(DATA / "stage" / "display" / "pdf_table_cover.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print("PDF 표", len(rows), dict(res))


if __name__ == "__main__":
    main()
