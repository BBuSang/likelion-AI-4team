"""띄어쓰기 방법 비교: 글자 간격(s49, 10%) vs LLM — 청크에 30자+ 붙어 있던 덩어리(data/stage/space_gap/runs.csv, s49 적용 전)로
  A 간격: PDF 글자 좌표에서 앞 글자와의 간격 / 글자 크기 > 10% 면 공백 (같은 줄 안에서만 — 줄이 바뀌는 자리는 지금 데이터처럼 붙임)
  B LLM : CHAT_MODEL 에 덩어리만 주고 '띄어쓰기만 넣기' (글자·기호 그대로인지 검사, 바뀌면 실패로 셈)
  판정  : A·B 가 다른 덩어리마다 PDF 의 그 부분 그림을 잘라 비전 모델에 주고 (A·B 순서는 무작위로 가림)
          ① 그림 속 원문 띄어쓰기와 더 같은 쪽 ② 한국어 맞춤법(표준 띄어쓰기)에 더 맞는 쪽
사용: python analysis/s50_space_compare.py prep | llm | judge | report   → data/stage/space_compare/
"""
import base64
import csv
import json
import os
import random
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal

import pymupdf
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT = DATA / "stage" / "space_compare"
THR = 0.10


def env():
    from dotenv import dotenv_values
    return dotenv_values(ROOT / ".env")


def client():
    from openai import OpenAI
    e = env()
    return OpenAI(api_key=e.get("OPENAI_API_KEY"), base_url=e.get("OPENAI_BASE_URL") or None), e["CHAT_MODEL"]


def prep():
    """덩어리마다 A(간격) 결과와 PDF 그림 조각"""
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "img").mkdir(exist_ok=True)
    T = {r["doc_id"]: r["title"] for r in csv.DictReader(open(DATA / "meta" / "documents.csv"))}
    runs = [r for r in csv.DictReader(open(DATA / "stage" / "space_gap" / "runs.csv")) if r["found"] == "1"]
    seen, items = set(), []
    for d in sorted({r["doc_id"] for r in runs}):
        pdf = pymupdf.open(DATA / "docs" / f"{T[d]}.pdf")
        S, INFO = [], []
        for pn, pg in enumerate(pdf):
            for b in pg.get_text("rawdict")["blocks"]:
                for l in b.get("lines", []):
                    ch = [c for s in l["spans"] for c in s["chars"] if c["c"].strip()]
                    for k, c in enumerate(ch):
                        size = (c["bbox"][3] - c["bbox"][1]) or 10
                        g = (c["origin"][0] - ch[k - 1]["bbox"][2]) / size if k else None
                        S.append(c["c"])
                        INFO.append((pn, c["bbox"], g))
        S = "".join(S)
        for r in runs:
            if r["doc_id"] != d:
                continue
            i = S.find(r["run"][:30])
            L = int(r["len"])
            run = S[i:i + L]
            if (d, run) in seen:   # 같은 문서의 같은 덩어리(청크 겹침)는 한 번만
                continue
            seen.add((d, run))
            a = "".join((" " if k and INFO[i + k][2] is not None and INFO[i + k][2] > THR else "") + run[k] for k in range(L))
            pn = INFO[i][0]
            bx = [INFO[j][1] for j in range(i, i + L) if INFO[j][0] == pn]
            rect = pymupdf.Rect(min(b[0] for b in bx) - 4, min(b[1] for b in bx) - 3, max(b[2] for b in bx) + 4, max(b[3] for b in bx) + 3)
            n = len(items)
            pdf[pn].get_pixmap(dpi=200, clip=rect).save(OUT / "img" / f"{n}.png")
            items.append({"n": n, "doc_id": d, "page": pn + 1, "run": run, "gap": a})
    json.dump(items, open(OUT / "items.json", "w"), ensure_ascii=False, indent=1)
    print("덩어리", len(items), "(중복 뺌)")


class Spaced(BaseModel):
    texts: list[str]


LLM_PROMPT = """아래 줄들은 금융상품 설명서·약관에서 뽑은 글인데 띄어쓰기가 모두 빠져 있습니다.
각 줄에 한국어 맞춤법(표준 띄어쓰기)에 맞게 띄어쓰기만 넣어 주세요.
- 글자·숫자·기호는 하나도 바꾸거나 더하거나 빼지 않음 (공백만 넣음)
- 입력은 JSON 배열, 같은 개수·같은 순서의 texts 배열로 돌려줌"""


def llm():
    cl, model = client()
    items = json.load(open(OUT / "items.json"))
    batches = [items[k:k + 15] for k in range(0, len(items), 15)]

    def one(batch):
        inp = json.dumps([it["run"] for it in batch], ensure_ascii=False)
        for a in range(3):
            try:
                r = cl.responses.parse(model=model, instructions=LLM_PROMPT, input=inp, text_format=Spaced)
                out = r.output_parsed.texts
                if len(out) == len(batch):
                    return [t.strip() for t in out]
            except Exception as e:  # noqa: BLE001
                print(" 실패", e, flush=True)
            time.sleep(3 * (a + 1))
        return [None] * len(batch)

    with ThreadPoolExecutor(4) as ex:
        res = list(ex.map(one, batches))
    flat = [t for b in res for t in b]
    ok = 0
    for it, t in zip(items, flat):
        it["llm"] = t
        it["llm_ok"] = bool(t) and t.replace(" ", "") == it["run"]
        ok += it["llm_ok"]
    json.dump(items, open(OUT / "items.json", "w"), ensure_ascii=False, indent=1)
    print(f"LLM 결과 {len(items)} · 글자 그대로 {ok} · 글자 바뀜/실패 {len(items) - ok}")


class Verdict(BaseModel):
    image: Literal["1", "2", "같음"]
    grammar: Literal["1", "2", "같음"]
    note: str


JUDGE = """그림은 금융상품 설명서 PDF 의 한 부분입니다. 아래 두 글은 그림 속 글을 띄어쓰기만 다르게 옮긴 것입니다.
① image: 그림 속 원문에 보이는 띄어쓰기와 더 같은 쪽 (글자 사이가 실제로 띄어져 있는지를 그림에서 확인. 줄이 바뀌는 자리는 판단에서 뺌)
② grammar: 한국어 맞춤법(표준 띄어쓰기)에 더 맞는 쪽
둘 다 같은 수준이면 '같음'. note 에 결정적 차이를 짧게 (예: '1은 "설명서 는"을 띄움')"""


def judge():
    cl, model = client()
    items = json.load(open(OUT / "items.json"))
    rnd = random.Random(7)
    todo = [it for it in items if it.get("llm_ok") and it["llm"] != it["gap"] and "verdict" not in it]

    def one(it):
        flip = rnd.random() < 0.5
        c1, c2 = (it["llm"], it["gap"]) if flip else (it["gap"], it["llm"])
        img = base64.b64encode((OUT / "img" / f"{it['n']}.png").read_bytes()).decode()
        for a in range(3):
            try:
                r = cl.responses.parse(model=model, instructions=JUDGE, text_format=Verdict, input=[{"role": "user", "content": [
                    {"type": "input_text", "text": f"1: {c1}\n2: {c2}"},
                    {"type": "input_image", "image_url": f"data:image/png;base64,{img}"}]}])
                v = r.output_parsed
                m = {"1": "llm" if flip else "gap", "2": "gap" if flip else "llm", "같음": "같음"}
                return {"image": m[v.image], "grammar": m[v.grammar], "note": v.note}
            except Exception as e:  # noqa: BLE001
                print(" 실패", e, flush=True)
                time.sleep(3 * (a + 1))
        return None

    with ThreadPoolExecutor(4) as ex:
        res = list(ex.map(one, todo))
    for it, v in zip(todo, res):
        if v:
            it["verdict"] = v
    json.dump(items, open(OUT / "items.json", "w"), ensure_ascii=False, indent=1)
    print("판정", sum(1 for v in res if v), "/", len(todo))


def report():
    import collections
    items = json.load(open(OUT / "items.json"))
    ok = [it for it in items if it.get("llm_ok")]
    same = [it for it in ok if it["llm"] == it["gap"]]
    v = [it["verdict"] for it in ok if "verdict" in it]
    print(f"덩어리 {len(items)} · LLM 글자 그대로 {len(ok)} (글자 바뀜 {len(items) - len(ok)}) · 두 방법 결과 같음 {len(same)} · 다름 {len(ok) - len(same)}")
    for k in ["image", "grammar"]:
        print(f"  {k:8}", dict(collections.Counter(x[k] for x in v)))
    def words(t):
        return t.split()
    print("  공백 수 합: 간격", sum(it["gap"].count(" ") for it in ok), "· LLM", sum(it["llm"].count(" ") for it in ok))
    with open(OUT / "report.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["n", "doc_id", "page", "image", "grammar", "note", "gap", "llm", "run"])
        w.writeheader()
        for it in items:
            vv = it.get("verdict") or {}
            w.writerow({"n": it["n"], "doc_id": it["doc_id"], "page": it["page"], "image": vv.get("image", "" if it.get("llm_ok") else "LLM 글자 바뀜"),
                        "grammar": vv.get("grammar", ""), "note": vv.get("note", ""), "gap": it["gap"], "llm": it.get("llm") or "", "run": it["run"]})


if __name__ == "__main__":
    {"prep": prep, "llm": llm, "judge": judge, "report": report}[sys.argv[1]]()
