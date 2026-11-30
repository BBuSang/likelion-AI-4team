"""PDF 표·글 상자 줄 캐시 — find_tables(레이아웃 모델)·get_text("dict") 를 쪽마다 한 번만 돌리고 저장
쓰는 곳: s55(PDF 칸 표) · s56(화면 글: PDF 표·줄바꿈 자리) · s57(화면 표 점검)
저장: data/stage/pdf_cache/<PDF 파일 이름>.json  (쪽 번호 → 표 목록·글 상자 줄)
다시 계산: PDF 크기·수정 시각, PyMuPDF 버전, s55.grid 코드가 바뀌면 그 문서 캐시를 버림
"""
import atexit
import hashlib
import inspect
import json
from pathlib import Path

import pymupdf

DATA = Path(__file__).resolve().parent.parent / "data"
DIR = DATA / "stage" / "pdf_cache"
_mem = {}
_dirty = set()
_docs = {}


def _page(pdf, pn):
    pdf = Path(pdf)
    if pdf not in _docs:
        _docs[pdf] = pymupdf.open(pdf)
    return _docs[pdf][pn - 1]


def _grid_src():
    import s55_pdf_tables as s55
    src = inspect.getsource(s55.grid) + inspect.getsource(s55.cell_text)
    return hashlib.md5(src.encode()).hexdigest()[:10]


def _key(pdf):
    st = pdf.stat()
    return f"{st.st_size}-{int(st.st_mtime)}-{pymupdf.VersionBind}-{_grid_src()}"


def _load(pdf):
    pdf = Path(pdf)
    if pdf not in _mem:
        f = DIR / f"{pdf.stem}.json"
        c = json.load(open(f)) if f.exists() else {}
        if c.get("key") != _key(pdf):
            c = {"key": _key(pdf), "tables": {}, "lines": {}}
        _mem[pdf] = c
    return _mem[pdf]


@atexit.register
def save():
    """새로 계산한 쪽이 있는 문서만 저장 (끝날 때 한 번)"""
    DIR.mkdir(parents=True, exist_ok=True)
    for pdf in list(_dirty):
        json.dump(_mem[pdf], open(DIR / f"{pdf.stem}.json", "w"), ensure_ascii=False)
    _dirty.clear()


def tables(pdf, pn):
    """pn 쪽(1부터) find_tables 표마다 {row_count, col_count, extract, grid, span} — grid·span 은 s55.grid 결과 (실패하면 None)"""
    import s55_pdf_tables as s55
    c = _load(pdf)
    k = str(pn)
    if k not in c["tables"]:
        out = []
        for tb in _page(pdf, pn).find_tables().tables:
            try:
                g, span = s55.grid(tb)
            except Exception:  # noqa: BLE001
                g, span = None, None
            out.append({"row_count": tb.row_count, "col_count": tb.col_count, "extract": tb.extract(), "grid": g, "span": span})
        c["tables"][k] = out
        _dirty.add(Path(pdf))
    res = []
    for t in c["tables"][k]:
        t = dict(t)
        if t["span"] is not None:                   # JSON 은 (rs, cs) 를 리스트로 저장 → 다시 튜플
            t["span"] = [[tuple(x) if x is not None else None for x in row] for row in t["span"]]
            t["grid"] = [list(r) for r in t["grid"]]
        res.append(t)
    return res


def lines(pdf, pn):
    """pn 쪽 글 상자마다 줄 [(줄 글, bbox, 가장 큰 글자 크기)] (get_text("dict"))"""
    c = _load(pdf)
    k = str(pn)
    if k not in c["lines"]:
        out = []
        for b in _page(pdf, pn).get_text("dict")["blocks"]:
            out.append([("".join(s["text"] for s in l["spans"]), list(l["bbox"]), max((s["size"] for s in l["spans"]), default=10))
                        for l in b.get("lines", [])])
        c["lines"][k] = out
        _dirty.add(Path(pdf))
    return [[(t, tuple(bb), sz) for t, bb, sz in blk] for blk in c["lines"][k]]


def page_count(pdf):
    c = _load(pdf)
    if "pages" not in c:
        c["pages"] = len(pymupdf.open(pdf))
        _dirty.add(Path(pdf))
    return c["pages"]
