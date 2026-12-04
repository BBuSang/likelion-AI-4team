"""text_v2 처음부터 다시 만들기 — 원래 추출 글(data/text)에서 고침 단계를 정한 순서로 모두 적용
예전에는 단계마다 data/text_v2 를 직접 덮어써서, 앞 단계를 다시 돌리면 뒤 단계 고침이 지워지고 순서가 worklog 에만 있었음
지금은 각 단계가 apply(store) 함수이고 이 스크립트가 순서를 가짐. API 는 부르지 않음 (LLM 결과는 각 단계 stage 파일을 씀)
  1 s40   표 재추출 1차 (쪽 md, report.csv 의 대상 쪽)
  2 s44   표 재추출 2차 (targets2.csv) + 앞뒤 '|' 없는 md 표 감싸기
  3 s48   그림 속 글자 넣기
  4 s49   띄어쓰기: 글자 간격 → LLM 보완(llm_fill.json) → 이름 붙이기(used_names)
  5 s53   표 손질(수동)
  6 s49   좁은 글꼴 띄어쓰기
  7 s55   PDF 칸 선으로 작은 표
  8 s58   D238 OCR 고친 글 + 표 손질(EDITS)
사용
  python analysis/s59_text_build.py            # data/runs/text_build/text_v2 에 만들고 지금 data/text_v2 와 문서마다 대조
  python analysis/s59_text_build.py snap       # 단계마다 예전 스냅샷(data/stage/table_v2/text_v2_before_*)과도 대조
  python analysis/s59_text_build.py apply      # 다시 만든 글을 data/text_v2 에 씀 (달라진 문서만, 그 뒤 s2 부터 다시)
고침을 더하거나 바꿀 때: 해당 단계의 stage 파일·목록을 고치고 → s59 로 확인 → apply (각 단계 스크립트로 text_v2 를 직접 고치지 않음)
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import s40_table_extract as s40  # noqa: E402
import s44_table_extract2 as s44  # noqa: E402
import s48_image_text as s48  # noqa: E402
import s49_space_gap as s49  # noqa: E402
import s53_table_manual as s53  # noqa: E402
import s55_pdf_tables as s55  # noqa: E402
import s58_ocr_review as s58  # noqa: E402
import text_store  # noqa: E402

DATA = text_store.DATA
OUT = DATA / "runs" / "text_build" / "text_v2"
SNAP = DATA / "stage" / "table_v2"


def steps():
    return [
        ("s40 표 재추출 1차", lambda st: s40.apply(st, s40.report_targets()), "text_v2_before_2nd"),
        ("s44 표 재추출 2차", lambda st: s44.apply(st), None),
        ("s44 md 표 감싸기", lambda st: s44.pipes_apply(st), "text_v2_before_ocr"),
        ("s48 그림 속 글자", lambda st: s48.apply(st), "text_v2_before_space"),
        ("s49 글자 간격 띄어쓰기", lambda st: s49.gap_apply(st), "text_v2_before_llmfill"),
        ("s49 LLM 띄어쓰기", lambda st: s49.llm_apply(st), "text_v2_before_names"),
        ("s49 이름 붙이기", lambda st: s49.names_apply(st), None),
        ("s53 표 손질", lambda st: s53.apply(st), "text_v2_before_narrow"),
        ("s49 좁은 글꼴", lambda st: s49.narrow(st), None),
        ("s55 PDF 칸 표", lambda st: s55.apply_tables(st), "text_v2_before_pdf_tables"),
        ("s58 OCR·표 손질", lambda st: s58.apply(st), None),
    ]


def diff(store, ref):
    """ref 폴더와 문서 글이 다른 doc_id"""
    return [d for d, t in store.T.items() if store.text(d) != (ref / f"{t}.txt").read_text()]


def build(snap=False):
    store = text_store.Store(DATA / "text").load_all()
    for name, fn, sp in steps():
        fn(store)
        line = f"[{name}]"
        if snap and sp and (SNAP / sp).exists():
            line += f"  스냅샷 {sp} 과 다른 문서 {diff(store, SNAP / sp)}"
        print(line, flush=True)
    store.save(OUT)
    cur = DATA / "text_v2"
    bad = diff(store, cur)
    print(f"다시 만든 text_v2 ↔ 지금 data/text_v2: 다른 문서 {len(bad)} {bad[:20]}")
    return store, bad


if __name__ == "__main__":
    arg = sys.argv[1] if sys.argv[1:] else ""
    store, bad = build(snap=arg == "snap")
    if arg == "apply":
        for d in bad:
            (DATA / "text_v2" / f"{store.T[d]}.txt").write_text(store.text(d))
        print(f"data/text_v2 에 쓴 문서 {len(bad)}")
