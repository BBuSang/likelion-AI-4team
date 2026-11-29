"""그림으로만 있는 글자 점검: 본문 쪽을 OCR(macOS Vision, 로컬)로 읽어 PDF 글자 층에 없는 글자를 찾는다
예: 퇴직연금 정기예금 설명서(D190) 2쪽 금리표 — 금리 숫자·'기본 이자율'·기준일이 그림으로 덮여 글자 층에 없음 → 추출·재추출·원문 대조 모두 글자 층 기준이라 놓침
방법: 쪽마다 OCR 낱말(글자·숫자만 남긴 2자 이상) 중 그 쪽 글자 층(공백 없앤 글)에 없는 것을 셈
  OCR 오인식도 '없음'으로 잡히므로 숫자 낱말과 비율을 같이 보고 걸러냄: 글자 층에 없는 숫자 낱말 3개 이상 또는 없는 낱말 비율 20% 이상(낱말 10개 이상)
  다운로드 워터마크(가려진 ID·이름)는 ocr_pdf.is_noise 와 '*' 포함 낱말 제외로 기록하지 않음
출력: data/stage/ocr_audit/report.csv (쪽별 낱말 수·없는 낱말 수·없는 숫자 예시)
사용: python analysis/s47_ocr_audit.py [--dpi 200]
"""
import argparse
import csv
import re
import sys
import time
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ocr_pdf  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT = DATA / "stage" / "ocr_audit"
KEEP = re.compile(r"[0-9A-Za-z가-힣%.]")
SKIP = {"D238"}   # 이미 OCR 로 만든 문서


def norm(t):
    return "".join(KEEP.findall(t))


def main(dpi):
    OUT.mkdir(parents=True, exist_ok=True)
    title = {r["doc_id"]: r["title"] for r in csv.DictReader(open(DATA / "meta" / "documents.csv"))}
    pages = [(r["doc_id"], int(r["page"])) for r in csv.DictReader(open(DATA / "meta" / "s3_pages.csv"))
             if r["role"] == "body" and r["doc_id"] not in SKIP]
    if not pages:
        sys.exit("쪽 목록이 비어 있음 (iCloud 에서 내려받지 않은 파일일 수 있음) — 멈춤")
    part = OUT / "report.partial.csv"   # 쪽마다 이어 쓰기 (중간에 멈춰도 이어서)
    rows = list(csv.DictReader(open(part))) if part.exists() else []
    done = {(r["doc_id"], int(r["page"])) for r in rows}
    t0, cur, doc = time.time(), None, None
    fp = open(part, "a", newline="")
    wr = None
    for n, (d, p) in enumerate(pages, 1):
        if (d, p) in done:
            continue
        if d != cur:
            for a in range(5):   # iCloud 동기화 중이면 잠깐 안 열릴 때가 있음
                try:
                    doc = pymupdf.open(DATA / "docs" / f"{title[d]}.pdf")
                    break
                except Exception:  # noqa: BLE001
                    time.sleep(3 * (a + 1))
            cur = d
        page = doc[p - 1]
        layer = norm(page.get_text("text"))
        lines = [l for l in ocr_pdf.ocr_png(page.get_pixmap(dpi=dpi).tobytes("png")) if not ocr_pdf.is_noise(l)]
        toks = [norm(w) for l in lines for w in l["text"].split() if "*" not in w]
        toks = [w for w in toks if len(w) >= 2]
        miss = [w for w in toks if w not in layer]
        miss_num = [w for w in miss if re.search(r"\d", w) and not re.fullmatch(r"\d{6,}", w)]
        flag = len(miss_num) >= 3 or (len(toks) >= 10 and len(miss) / len(toks) >= 0.2)
        rows.append({"doc_id": d, "page": p, "title": title[d], "ocr_words": len(toks), "missing": len(miss),
                     "missing_num": len(miss_num), "flag": int(flag),
                     "missing_num_ex": " ".join(dict.fromkeys(miss_num))[:120],
                     "missing_ex": " ".join(dict.fromkeys(w for w in miss if w not in miss_num))[:120],
                     "images": len(page.get_images())})
        if wr is None:
            wr = csv.DictWriter(fp, fieldnames=list(rows[-1]))
            if not done:
                wr.writeheader()
        wr.writerow(rows[-1])
        fp.flush()
        if n % 100 == 0:
            print(f"  {n}/{len(pages)}쪽 · {time.time() - t0:.0f}초 · 걸린 쪽 {sum(int(r['flag']) for r in rows)}", flush=True)
    with open(OUT / "report.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    fl = [r for r in rows if int(r["flag"])]
    print(f"본문 {len(rows)}쪽 중 걸린 쪽 {len(fl)} · 문서 {len({r['doc_id'] for r in fl})} → {OUT / 'report.csv'}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dpi", type=int, default=200)
    main(ap.parse_args().dpi)
