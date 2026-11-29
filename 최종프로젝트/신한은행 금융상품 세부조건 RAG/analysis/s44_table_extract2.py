"""표 2차 재추출: 1차(s40)에서 빠진 쪽 중 청크에 '짧은 줄 5줄 이상 연속'(세로로 풀린 표)이 남은 쪽을 같은 방식으로 md 로
1차 대상 기준(3열 이상 표 감지 · 짧은 줄 8줄 이상)에 안 걸린 선 없는 작은 표(예: 기간 × 금리 2줄 표)가 세로로 남아 있었음
- 대상: 청크(재추출 적용 후)에 10자 이하 짧은 줄이 5줄 이상 이어지는 쪽 중 1차에서 다루지 않은 쪽 (D238 제외) → data/stage/table_v2/targets2.csv
- 방식·통과 기준: s40 과 같음 (쪽 이미지 + PyMuPDF 원문 글자 → md, 빠진 글자 0 · 원문에 없는 낱말 0)
- 결과: 통과한 쪽만 data/text_v2 의 그 쪽을 바꿈 (나머지 쪽은 그대로)
사용
  python analysis/s44_table_extract2.py targets   # 대상 쪽 목록
  python analysis/s44_table_extract2.py run       # API 호출 (이미 뽑은 쪽은 건너뜀)
  python analysis/s44_table_extract2.py build     # 검사 + text_v2 반영 + data/stage/table_v2/report2.csv
  python analysis/s44_table_extract2.py pipes     # text_v2 전체: 앞뒤 '|' 없는 md 표 감싸기
"""
import collections
import csv
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent))
import s39_table_trial as trial  # noqa: E402
import s40_table_extract as s40  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
STAGE = DATA / "stage" / "table_v2"
PAGES = STAGE / "pages"
TARGETS = STAGE / "targets2.csv"
SHORT, RUN = 10, 5


def short_run(text):
    run = best = 0
    for x in text.split("\n"):
        s = x.strip()
        run = run + 1 if 0 < len(s) <= SHORT and not s.startswith("|") else 0
        best = max(best, run)
    return best


def targets():
    done = {(r["doc_id"], int(r["page"])) for r in csv.DictReader(open(STAGE / "report.csv"))}
    pages = {}
    for line in open(DATA / "chunks" / "chunks.jsonl"):
        c = json.loads(line)
        if c["doc_id"] in s40.SKIP_DOCS:
            continue
        b = short_run(c["content"])
        if b >= RUN:
            for p in range(c["page"], (c.get("page_end") or c["page"]) + 1):
                if (c["doc_id"], p) not in done:
                    pages[(c["doc_id"], p)] = max(pages.get((c["doc_id"], p), 0), b)
    title = {r["doc_id"]: r["title"] for r in s40.docs()}
    with open(TARGETS, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["doc_id", "title", "page", "short_run"])
        for (d, p), b in sorted(pages.items()):
            w.writerow([d, title[d], p, b])
    print(f"대상 {len(pages)}쪽 · 문서 {len({d for d, _ in pages})}개 → {TARGETS}")


def load_targets():
    return [(r["doc_id"], r["title"], int(r["page"])) for r in csv.DictReader(open(TARGETS))]


def run():
    from dotenv import load_dotenv
    from openai import OpenAI
    load_dotenv(ROOT / ".env")
    client, model = OpenAI(), os.environ["CHAT_MODEL"]
    todo = [t for t in load_targets() if not (PAGES / f"{t[0]}_p{t[2]}.md").exists()]
    print(f"남은 쪽 {len(todo)}개", flush=True)

    def one(t):
        doc_id, title, pn = t
        doc = pymupdf.open(DATA / "docs" / f"{title}.pdf")
        for attempt in range(3):
            try:
                md = trial.by_vision(doc[pn - 1], client, model, grounded=True)
                (PAGES / f"{doc_id}_p{pn}.md").write_text(md + "\n")
                return
            except Exception as e:  # noqa: BLE001
                print(f"  {doc_id} p{pn} 실패 {attempt + 1}: {e}", flush=True)
                time.sleep(5 * (attempt + 1))

    with ThreadPoolExecutor(8) as ex:
        list(ex.map(one, todo))


def build():
    rows, by_doc = [], collections.defaultdict(list)
    for d, title, pn in load_targets():
        by_doc[(d, title)].append(pn)
    for (d, title), pns in sorted(by_doc.items()):
        f = DATA / "text_v2" / f"{title}.txt"
        pages = s40.split_pages(f.read_text())
        doc = pymupdf.open(DATA / "docs" / f"{title}.pdf")
        changed = False
        for pn in sorted(pns):
            mf = PAGES / f"{d}_p{pn}.md"
            if not mf.exists():
                rows.append({"doc_id": d, "page": pn, "status": "없음"})
                continue
            md = mf.read_text()
            c = s40.check(doc[pn - 1].get_text("text"), md)
            ok = c["missing"] == 0 and c["invented"] == 0
            rows.append({"doc_id": d, "page": pn, "status": "통과" if ok else "불통과", **c})
            if ok:
                pages[pn] = md.rstrip("\n") + "\n"
                changed = True
        if changed:
            f.write_text("".join(f"\n\n=== p.{n} ===\n{t}" for n, t in sorted(pages.items())))
    keys = ["doc_id", "page", "status", "missing", "invented", "extra", "missing_ex", "invented_ex"]
    with open(STAGE / "report2.csv", "w", newline="") as fp:
        w = csv.DictWriter(fp, fieldnames=keys, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    print(f"대상 {len(rows)}쪽: {dict(collections.Counter(x['status'] for x in rows))}")


BARE_SEP = __import__("re").compile(r"^\s*:?-{3,}:?(\s*\|\s*:?-{3,}:?)+\s*$")


def norm_tables(md):
    """앞뒤 '|' 없이 쓴 md 표(머리글 줄 · '---|---' · 값 줄)를 '| … |' 로 감쌈.
    s6 줄 잇기는 '|' 로 시작하는 줄만 표로 보고 안 이어서, 감싸지 않으면 구분선과 값 줄이 한 줄로 붙음 (D202 쏠편한 정기예금)"""
    L = md.split("\n")
    wrap = lambda s: "| " + s.strip().strip("|").strip() + " |"
    for i, x in enumerate(L):
        if BARE_SEP.match(x) and not x.strip().startswith("|") and i > 0 and "|" in L[i - 1]:
            L[i - 1], L[i] = wrap(L[i - 1]), wrap(L[i])
            j = i + 1
            while j < len(L) and "|" in L[j] and L[j].strip() and not L[j].strip().startswith("|"):
                L[j] = wrap(L[j])
                j += 1
    return "\n".join(L)


def pipes():
    """data/text_v2 전체에서 앞뒤 '|' 없는 md 표를 감쌈 (글자는 그대로, '|' 만 더함)"""
    n_files = n_pages = 0
    for f in sorted((DATA / "text_v2").glob("*.txt")):
        pages = s40.split_pages(f.read_text())
        new = {p: norm_tables(t) for p, t in pages.items()}
        ch = [p for p in pages if new[p] != pages[p]]
        if ch:
            f.write_text("".join(f"\n\n=== p.{n} ===\n{t}" for n, t in sorted(new.items())))
            n_files += 1
            n_pages += len(ch)
            print(f"  {f.stem}: 쪽 {ch}")
    print(f"'|' 감싼 쪽 {n_pages} · 문서 {n_files}")


if __name__ == "__main__":
    {"targets": targets, "run": run, "build": build, "pipes": pipes}[sys.argv[1]]()
