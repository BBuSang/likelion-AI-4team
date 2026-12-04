"""그림 속 글자 넣기: PDF 글자 층에 없고 그림으로만 있는 내용(s47 OCR 점검에서 찾은 쪽)을 쪽 글(data/text_v2)에 넣는다
방식: 쪽 이미지 + [글자 층](정확) + [OCR 글자](그림 속 글자 포함, 틀릴 수 있음)을 주고 쪽 전체를 md 로 다시 씀
검사 (둘 다 만족해야 그 쪽을 바꿈, 아니면 지금 글 유지)
  1) 글자 층 보존: 글자 층의 글자(글자·숫자·%·.)가 하나도 빠지지 않음 (s40 check 의 missing 0)
  2) 더한 글자 이중 확인: md 의 낱말이 모두 글자 층 또는 OCR 글자에 있음 — 모델이 그림을 보고 읽은 글자와 OCR 이 읽은 글자가 같아야 통과
     (숫자 오인식은 둘 다 같은 자리에서 같은 글자로 틀려야만 통과하므로, 금리표처럼 중요한 쪽은 원본 그림과 따로 눈 대조)
대상: s47 report 에서 '실제 내용이 그림에만 있음'으로 분류한 쪽 (그래프 눈금·OCR 오인식 쪽 제외) — PAGES
사용
  python analysis/s48_image_text.py run     # API 호출 → data/stage/image_text/pages/{doc}_p{쪽}.md
  python analysis/s48_image_text.py build   # 검사 + text_v2 반영 (바꾸기 전 쪽 글은 data/stage/image_text/before/) + report.csv
"""
import base64
import collections
import csv
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ocr_pdf  # noqa: E402
import s39_table_trial as trial  # noqa: E402
import s40_table_extract as s40  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
STAGE = DATA / "stage" / "image_text"
KEEP = re.compile(r"[0-9A-Za-z가-힣%.]")

# (doc_id, 쪽, 그림에만 있는 내용)
PAGES = [
    ("D234", 4, "유의사항 한 쪽 전체"),
    ("D190", 2, "기본·약정 이자율 금리표 숫자·기준일"),
    ("D190", 5, "예금보호 표시"),
    ("D085", 6, "그림 영역"), ("D085", 7, "연체이자 안내 그림"), ("D085", 9, "그림 영역"),
    ("D145", 2, "입금한도 예시표"),
    ("D044", 8, "금 가격 환산 예시"), ("D046", 8, "금 가격 환산 예시"), ("D048", 8, "금 가격 환산 예시"),
    ("D050", 8, "금 가격 환산 예시"), ("D052", 8, "금 가격 환산 예시"), ("D197", 8, "은 가격 환산 예시"),
    ("D044", 12, "거래 예시"), ("D048", 12, "거래 예시"), ("D052", 12, "거래 예시"),
    ("D043", 1, "과거 수익률"), ("D049", 1, "과거 수익률"),
    ("D208", 3, "날짜 예시 그림"), ("D109", 3, "날짜 예시 그림"), ("D133", 2, "날짜 예시 그림"),
    ("D075", 1, "그림 영역"),
]

# 2) 불통과 쪽 중 원본 그림과 눈으로 대조해 맞는 쪽 (OCR 이 틀린 낱말: 철회기→철회가, 주1)→주1 등)
#    pages_raw/ 의 모델 출력에서 그래프 설명·범례 줄을 지우고, 날짜 그림은 '기간 : 내용' 줄로, 수식은 평문으로 고침
#    이 쪽들은 1) 글자 층 보존 검사만 다시 함
CHECKED = {("D234", 4), ("D190", 2), ("D190", 5), ("D145", 2), ("D046", 8), ("D048", 8), ("D052", 8), ("D197", 8),
           ("D043", 1), ("D208", 3), ("D133", 2)}

PROMPT = """아래 [글자 층]은 이 쪽 PDF 의 글자 층을 그대로 뽑은 것입니다(정확함). 그런데 이 쪽에는 글자 층에 없고 그림으로만 들어 있는 내용(표 숫자, 안내 문구, 예시 등)이 있습니다.
[OCR 글자]는 쪽 그림 전체를 글자 인식으로 읽은 것으로, 그림 속 글자도 담겨 있지만 틀린 글자가 있을 수 있습니다.
쪽 이미지를 보고 이 쪽 전체를 마크다운으로 다시 써 주세요.
- [글자 층]의 글자는 빠짐없이 한 번씩, 글자 층에 적힌 그대로 씀 (오타도 그대로)
- 그림으로만 있는 내용은 이미지를 보고 [OCR 글자]에서 같은 글자를 찾아 그 자리에 넣음. 이미지와 OCR 이 다르면 이미지를 따르되, OCR 에 없는 낱말은 쓰지 않음
- 그래프의 눈금(연도·가격·% 축)·로고·워터마크는 쓰지 않음
- 원문에 없는 머리글·설명을 만들지 않음. 설명 없이 md 본문만 출력
"""


def norm(t):
    return "".join(KEEP.findall(t))


def titles():
    return {r["doc_id"]: r["title"] for r in csv.DictReader(open(DATA / "meta" / "documents.csv"))}


def ocr_text(page):
    lines = [l for l in ocr_pdf.ocr_png(page.get_pixmap(dpi=200).tobytes("png")) if not ocr_pdf.is_noise(l)]
    return "\n".join(" ".join(c["text"] for c in row) for row in ocr_pdf.reading_order(lines))


def run():
    from dotenv import load_dotenv
    from openai import OpenAI
    load_dotenv(ROOT / ".env")
    client, model = OpenAI(), os.environ["CHAT_MODEL"]
    (STAGE / "pages").mkdir(parents=True, exist_ok=True)
    (STAGE / "ocr").mkdir(parents=True, exist_ok=True)
    T = titles()
    todo = [(d, p) for d, p, _ in PAGES if not (STAGE / "pages" / f"{d}_p{p}.md").exists()]
    pre = {}
    for d, p in todo:   # OCR 은 로컬에서 먼저 (스레드 안 쓰고)
        page = pymupdf.open(DATA / "docs" / f"{T[d]}.pdf")[p - 1]
        pre[(d, p)] = ocr_text(page)
        (STAGE / "ocr" / f"{d}_p{p}.txt").write_text(pre[(d, p)])
    print("OCR", len(pre), "쪽", flush=True)

    def one(dp):
        d, p = dp
        page = pymupdf.open(DATA / "docs" / f"{T[d]}.pdf")[p - 1]
        url = "data:image/png;base64," + base64.b64encode(page.get_pixmap(dpi=150).tobytes("png")).decode()
        text = PROMPT + trial.RULES + "\n\n[글자 층]\n" + page.get_text("text") + "\n\n[OCR 글자]\n" + pre[dp]
        for a in range(3):
            try:
                r = client.chat.completions.create(model=model, messages=[{"role": "user", "content": [
                    {"type": "text", "text": text}, {"type": "image_url", "image_url": {"url": url}}]}])
                (STAGE / "pages" / f"{d}_p{p}.md").write_text(r.choices[0].message.content.strip() + "\n")
                return
            except Exception as e:  # noqa: BLE001
                print(" 실패", d, p, e, flush=True)
                time.sleep(5 * (a + 1))

    with ThreadPoolExecutor(6) as ex:
        list(ex.map(one, todo))


def build():
    import text_store
    store = text_store.Store()
    rows = apply(store, before=True)
    store.save()
    report(rows)


def apply(store, before=False):
    """검사를 통과한 쪽만 그림 속 글자를 넣은 md 로 (before: 바꾸기 전 쪽 글을 data/stage/image_text/before/ 에 남김)"""
    T = titles()
    (STAGE / "before").mkdir(parents=True, exist_ok=True)
    rows = []
    for d, p, why in PAGES:
        f = STAGE / "pages" / f"{d}_p{p}.md"
        if not f.exists():
            rows.append({"doc_id": d, "page": p, "why": why, "status": "없음"})
            continue
        md = f.read_text()
        page = pymupdf.open(DATA / "docs" / f"{T[d]}.pdf")[p - 1]
        layer = page.get_text("text")
        ocr = (STAGE / "ocr" / f"{d}_p{p}.txt").read_text()
        c = s40.check(layer, md)   # missing = 글자 층에서 빠진 글자
        pool = norm(layer) + "\n" + norm(ocr)
        words = [norm(w) for w in re.split(r"[\s|]+|<br>|-{3,}", md)]
        invented = [w for w in words if w and w not in pool]
        added = [w for w in words if w and w not in norm(layer)]
        eye = (d, p) in CHECKED
        ok = c["missing"] == 0 and (not invented or eye) and added
        st = ("눈 대조 통과" if eye and invented else "통과") if ok else "불통과"
        rows.append({"doc_id": d, "page": p, "why": why, "status": st, "missing": c["missing"],
                     "invented": len(invented), "invented_ex": " ".join(invented[:6]), "added": len(added),
                     "added_ex": " ".join(dict.fromkeys(added))[:150]})
        if ok:
            pages = store.pages(d)
            bf = STAGE / "before" / f"{d}_p{p}.md"
            if before and not bf.exists():
                bf.write_text(pages[p])
            pages[p] = md.rstrip("\n") + "\n"
    return rows


def report(rows):
    keys = ["doc_id", "page", "why", "status", "missing", "invented", "added", "invented_ex", "added_ex"]
    with open(STAGE / "report.csv", "w", newline="") as fp:
        w = csv.DictWriter(fp, fieldnames=keys, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    print(dict(collections.Counter(r["status"] for r in rows)))
    for r in rows:
        print(f"  {r['status']} {r['doc_id']} p{r['page']} {r['why']} | 더한 낱말 {r.get('added', '-')} · 빠진 글자 {r.get('missing', '-')} · OCR에도 없는 낱말 {r.get('invented', '-')} {r.get('invented_ex', '')}")


if __name__ == "__main__":
    {"run": run, "build": build}[sys.argv[1]]()
