"""표 손질(수동) — 형식 점검(s52)에서 규칙(s2 표 정리)으로 못 고친 표를 원본 쪽 그림과 대조해 text_v2 에서 직접 고침
  D101 p.1~2  우대이자율 표가 쪽을 넘으며 바깥 칸 '우대이자율 (2026.09.11 현재, 세전)'과 머리글 '우대 이자율'이 두 쪽에 갈라져
              2쪽에 4칸 행('| 현재, 세전) |  |  | 이자율 |', 첫 칸이 빈 행)으로 뽑힘 → 1쪽 3칸 표에 이어지게
  D021 p.2    통화별 1일 입금 한도 표가 칸마다 줄로 풀림 (s55 PDF 칸 표 만들기에서 칸 글을 쪽 글에서 못 찾은 표) → md 표
  D083 p.2    중도해지 수수료율 표(3개월 미만 | 6개월 미만 / 0.05% | 0.00%)가 앞뒤 '|' 없는 줄로 뽑혀 한 줄로 이어짐 → md 표
글자는 옮기기만 함 (빈 칸·표 기호 외에 더하거나 빼는 글자 없음 — 아래 check 로 확인)
사용: python analysis/s53_table_manual.py   (이미 고친 쪽은 건너뜀, 고치기 전 쪽 글은 data/stage/table_manual/before/)
"""
import csv
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import s40_table_extract as s40  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT = DATA / "stage" / "table_manual"
KEEP = re.compile(r"[0-9A-Za-z가-힣%.]")

# (문서, 쪽, 바꿀 글, 새 글)
FIXES = [
    ("D101", 1, "우대이자율 (2026.09.11  \n다음의", "우대이자율 (2026.09.11 현재, 세전)\n다음의"),
    ("D101", 1, "| 항목 | 우대 요건 | 우대 |", "| 항목 | 우대 요건 | 우대 이자율 |"),
    ("D101", 2, "| 현재, 세전) |  |  | 이자율 |\n|---|---|---|---|\n", ""),   # '현재, 세전)'·'이자율'은 1쪽으로 옮김
    ("D101", 2, "|  | 패밀리금융 우대 |", "| 패밀리금융 우대 |"),
    ("D101", 2, "|  | 가족급여 우대 |", "| 가족급여 우대 |"),
    ("D021", 2, "통화\n1일 입금 한도\n\n33종 통화주1)\nUSD 1 상당액 ~ USD 5,000 상당액\n\n9종 통화주2)\nUSD 1 상당액 ~ USD 1,000 상당액",
     "| 통화 | 1일 입금 한도 |\n|---|---|\n| 33종 통화주1) | USD 1 상당액 ~ USD 5,000 상당액 |\n| 9종 통화주2) | USD 1 상당액 ~ USD 1,000 상당액 |"),
    ("D083", 2, "중도해지 수수료율 ( 계약기간 시작일로부터의 경과일수 기준, 모집기간 제외 )  \n3개월 미만 | 6개월 미만  \n0.05% | 0.00%",
     "중도해지 수수료율 ( 계약기간 시작일로부터의 경과일수 기준, 모집기간 제외 )\n\n| 3개월 미만 | 6개월 미만 |\n|---|---|\n| 0.05% | 0.00% |"),
]


def main():
    T = {r["doc_id"]: r["title"] for r in csv.DictReader(open(DATA / "meta" / "documents.csv"))}
    (OUT / "before").mkdir(parents=True, exist_ok=True)
    for d in sorted({f[0] for f in FIXES}):
        tf = DATA / "text_v2" / f"{T[d]}.txt"
        pages = s40.split_pages(tf.read_text())
        old_all = "".join(pages.values())
        n = 0
        for dd, p, a, b in FIXES:
            if dd != d:
                continue
            if a in pages[p]:
                bf = OUT / "before" / f"{d}_p{p}.txt"
                if not bf.exists():
                    bf.write_text(pages[p])
                pages[p] = pages[p].replace(a, b, 1)
                n += 1
            elif b and b in pages[p]:
                pass                                   # 이미 고침
            else:
                print("  못 찾음", d, p, a[:40])
        new_all = "".join(pages.values())
        moved = sorted("".join(KEEP.findall(new_all))) == sorted("".join(KEEP.findall(old_all)))
        print(d, "고친 곳", n, "· 글자 그대로(순서 무관)", moved)
        if n and moved:
            tf.write_text("".join(f"\n\n=== p.{k} ===\n{t}" for k, t in sorted(pages.items())))


if __name__ == "__main__":
    main()
