"""띄어쓰기 되살리기: PDF 글자 층에 공백 문자가 없고 띄어쓰기를 글자 사이 간격으로만 그린 문서
예: 신한 생계비계좌 특약(D146) — 글자 층을 읽으면 '이예금은민사집행법및…'처럼 붙어 나옴
    (추출·재추출·원문 대조가 모두 공백을 무시해서 놓침)
방법: 글자 좌표(rawdict)에서 앞 글자 오른쪽 끝 ~ 이 글자 시작 간격이 글자 크기의 10% 넘으면 그 자리에 공백
      (기준 비교 data/stage/space_gap: 0%는 낱말 안 미세 간격까지 잡아 '상 품은'·'1 7 시경', 20%는 작은 글씨 줄을 놓침)
      PDF 줄마다 공백을 넣은 줄을 만들고, 쪽 글(data/text_v2)에서 원래 줄 글자열을 찾아 바꿈 → 글자는 그대로, 공백만 더함
대상: 청크에 띄어쓰기 없이 30자 넘게 붙은 덩어리가 있는 문서 (data/stage/space_gap/runs.csv, 20% 넘는 간격이 있거나 10% 기준에서 공백이 생기는 문서)
보완(llm): 간격으로 띄운 뒤에도 한글 12자 넘게 붙은 낱말(PDF 간격이 10% 미만인 기울임체·좁은 줄)만 CHAT_MODEL 로 띄어쓰기
      (방법 비교 s50: 간격은 원문 그림과 같음 236 대 14, LLM 은 맞춤법 253 대 7 — 원문을 따르는 간격을 기본으로, 못 띄운 곳만 LLM)
      글자가 그대로인 결과만 씀, 결과는 data/stage/space_gap/llm_fill.json 에 남김
이름 붙이기(names): LLM 이 상품명·문서명까지 맞춤법대로 쪼갬 ('은행 여신 거래 기본 약관', '주택도시기금 대출 거래 약정서')
      → 근거 문서는 원문 표기가 맞음 (고유명사·전문용어는 붙여 써도 됨, 같은 이름은 다른 곳에서 붙여 99번)
      LLM 이 넣은 공백마다 앞뒤 한글 낱말을 붙인 꼴과 띄운 꼴이 LLM 보완 전 전체 쪽 글에 몇 번 나오는지 세어
      붙인 꼴이 더 많거나 상품명·문서 제목에 붙어 있으면 공백을 뺌 (s6 줄 잇기처럼 다른 곳의 표기를 따름)
좁은 글꼴(narrow): 장평을 줄인 줄은 낱말 사이 간격이 글자 크기의 7~10% 라 10% 기준에 못 미침 ('다음각조항을확약합니다', D066)
      → 쪽 글에 남은 한글 7자+ 덩어리를 PDF 글자열에서 찾아, 덩어리 안 간격이 '거의 0(3% 미만)'과 '5~10%' 두 무리로 뚜렷이 나뉘고
        3% 미만이 더 많을 때만 5% 넘는 자리를 띄움 (글자마다 고르게 띄운 제목 '금융투자상품이므로' 6~9% 는 3% 미만이 없어 뺌)
사용: python analysis/s49_space_gap.py [llm | names | narrow]   → data/text_v2 반영 (바꾸기 전 쪽 글은 data/stage/space_gap/before/), report.csv
"""
import csv
import re
import sys
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent))
import s40_table_extract as s40  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT = DATA / "stage" / "space_gap"
THR = 0.10
DOCS = ["D234", "D085", "D066", "D049", "D043", "D045", "D061", "D196", "D051", "D195", "D047", "D146", "D145"]
KEEP = re.compile(r"[0-9A-Za-z가-힣%.]")


def spaced_lines(page):
    """PDF 줄마다 (원래 글자열, 공백 넣은 글자열) — 공백을 하나라도 더한 줄만"""
    out = []
    for b in page.get_text("rawdict")["blocks"]:
        for l in b.get("lines", []):
            ch = [c for s in l["spans"] for c in s["chars"]]
            raw, sp = "", ""
            for k, c in enumerate(ch):
                if k and c["c"] != " " and ch[k - 1]["c"] != " ":
                    size = (c["bbox"][3] - c["bbox"][1]) or 10
                    if (c["origin"][0] - ch[k - 1]["bbox"][2]) / size > THR:
                        sp += " "
                raw += c["c"]
                sp += c["c"]
            raw, sp = raw.strip(), sp.strip()
            if sp != raw and len(raw.replace(" ", "")) >= 4:
                out.append((raw, sp))
    return out


RUN = re.compile(r"[가-힣0-9()·,.]{30,}")


def fill_runs(text, page):
    """보완: 줄 나눔이 PDF 와 달라 줄 단위로 못 바꾼 곳 — 쪽 글에 남은 30자+ 붙은 덩어리를 PDF 글자열(공백 뺀)에서 찾아 간격대로 공백"""
    S, G = [], []
    for b in page.get_text("rawdict")["blocks"]:
        for l in b.get("lines", []):
            ch = [c for s in l["spans"] for c in s["chars"] if c["c"].strip()]
            for k, c in enumerate(ch):
                size = (c["bbox"][3] - c["bbox"][1]) or 10
                S.append(c["c"])
                G.append((c["origin"][0] - ch[k - 1]["bbox"][2]) / size if k else 1.0)   # 줄이 바뀌는 자리는 공백
    S = "".join(S)

    def one(m):
        r = m.group(0)
        i = S.find(r)
        if i < 0 or S.find(r, i + 1) >= 0:
            return r
        return "".join((" " if k and G[i + k] > THR else "") + r[k] for k in range(len(r)))
    return RUN.sub(one, text)


def main():
    import text_store
    store = text_store.Store()
    rows = gap_apply(store, before=True)
    store.save()
    report(rows)


def gap_apply(store, before=False):
    """글자 간격으로 공백 되살리기 (before: 바꾸기 전 쪽 글을 data/stage/space_gap/before/ 에 남김)"""
    T = store.T
    (OUT / "before").mkdir(parents=True, exist_ok=True)
    rows = []
    for d in DOCS:
        pages = store.pages(d)
        pdf = pymupdf.open(DATA / "docs" / f"{T[d]}.pdf")
        for p in sorted(pages):
            lines = spaced_lines(pdf[p - 1])
            if not lines:
                continue
            old = pages[p]
            new, hit, miss = old, 0, 0
            for raw, sp in sorted(lines, key=lambda x: -len(x[0])):   # 긴 줄부터 (짧은 줄이 긴 줄 안에 들어 있는 경우)
                if raw in new:
                    new = new.replace(raw, sp)
                    hit += 1
                else:
                    miss += 1
            new = fill_runs(new, pdf[p - 1])
            if "".join(KEEP.findall(new)) != "".join(KEEP.findall(old)):
                rows.append({"doc_id": d, "page": p, "status": "글자 달라짐 — 안 바꿈", "lines": len(lines), "hit": hit, "miss": miss})
                continue
            if new != old:
                bf = OUT / "before" / f"{d}_p{p}.txt"
                if before and not bf.exists():
                    bf.write_text(old)
                pages[p] = new
            rows.append({"doc_id": d, "page": p, "status": "바꿈" if new != old else "그대로", "lines": len(lines), "hit": hit, "miss": miss,
                         "added_spaces": new.count(" ") - old.count(" ")})
    return rows


def report(rows):
    with open(OUT / "report.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["doc_id", "page", "status", "lines", "hit", "miss", "added_spaces"])
        w.writeheader()
        w.writerows(rows)
    ch = [r for r in rows if r["status"] == "바꿈"]
    print(f"문서 {len(DOCS)} · 바꾼 쪽 {len(ch)} · 공백 더한 줄 {sum(r['hit'] for r in rows)} · 쪽 글에서 못 찾은 줄 {sum(r['miss'] for r in rows)} · 더한 공백 {sum(r.get('added_spaces', 0) for r in ch)}")
    for r in rows:
        if r["status"] != "바꿈" or r["miss"]:
            print(" ", r)


LONG = re.compile(r"\S*[가-힣]{12,}\S*")


def llm_fill():
    import json
    from dotenv import dotenv_values
    from openai import OpenAI
    from pydantic import BaseModel

    class Spaced(BaseModel):
        texts: list[str]

    e = dotenv_values(ROOT / ".env")
    cl = OpenAI(api_key=e.get("OPENAI_API_KEY"), base_url=e.get("OPENAI_BASE_URL") or None)
    import text_store
    store = text_store.Store()
    texts = {d: store.text(d) for d in DOCS}
    words = sorted({w for t in texts.values() for w in LONG.findall(t) if "|" not in w and "<" not in w})
    print("한글 12자+ 붙은 낱말", len(words))
    if not words:
        return
    r = cl.responses.parse(model=e["CHAT_MODEL"], text_format=Spaced, input=json.dumps(words, ensure_ascii=False), instructions=(
        "아래 JSON 배열의 글은 금융상품 설명서·약관에서 뽑은 글인데 띄어쓰기가 빠져 있습니다. 각 글에 한국어 맞춤법(표준 띄어쓰기)에 맞게 "
        "띄어쓰기만 넣어 주세요. 글자·숫자·기호는 바꾸거나 더하거나 빼지 않음. 같은 개수·같은 순서의 texts 배열로 돌려줌"))
    out = r.output_parsed.texts
    assert len(out) == len(words), (len(out), len(words))
    fill = {w: o.strip() for w, o in zip(words, out) if o.strip().replace(" ", "") == w and o.strip() != w}
    json.dump({"words": words, "llm": out, "used": fill}, open(OUT / "llm_fill.json", "w"), ensure_ascii=False, indent=1)
    print("LLM 결과 글자 그대로·띄어쓰기 있음", len(fill), "/", len(words))
    llm_apply(store)
    store.save()
    for w in words:
        print(" ", w, "→", fill.get(w, "(그대로)"))


def llm_apply(store):
    """LLM 띄어쓰기 결과(llm_fill.json 'used' — API 는 llm_fill 에서 한 번만)를 글자 그대로인 문서에만"""
    import json
    fill = json.load(open(OUT / "llm_fill.json"))["used"]
    for d in DOCS:
        t = store.text(d)
        new = t
        for w in sorted(fill, key=len, reverse=True):
            new = new.replace(w, fill[w])
        if "".join(KEEP.findall(new)) != "".join(KEEP.findall(t)):
            print("글자 달라짐 — 안 바꿈", d)
            continue
        if new != t:
            store.set_text(d, new)


def names():
    """LLM 띄어쓰기의 공백마다 붙인 꼴·띄운 꼴을 LLM 보완 전 글에서 세어 고칠 꼴을 정하고(llm_fill.json 'used_names') text_v2 에 반영"""
    import json
    import text_store
    D = DATA / "stage" / "table_v2" / "text_v2_before_llmfill"
    corp = "\n".join(LONG.sub(" ", p.read_text()) for p in D.glob("*.txt"))   # 붙은 덩어리 자체는 셈에서 뺌
    nm = "\n".join([r["title"] for r in csv.DictReader(open(DATA / "meta" / "documents.csv"))]
                    + [r["name"] for r in csv.DictReader(open(DATA / "meta" / "products.csv"))])
    j = json.load(open(OUT / "llm_fill.json"))
    adj, log = {}, []
    for w, o in j["used"].items():
        t = o.split(" ")
        out = t[0]
        for k in range(1, len(t)):
            a = re.search(r"[가-힣]*$", t[k - 1]).group(0)
            b = re.match(r"[가-힣]*", t[k]).group(0)
            join = False
            if a and b:
                nj, ns = corp.count(a + b), corp.count(a + " " + b)
                in_name = (a + b) in nm and (a + " " + b) not in nm
                join = in_name or nj > ns
                if join:
                    log.append(f"{a}|{b} 붙임 {nj}:{ns}{' (이름)' if in_name else ''}")
            out += ("" if join else " ") + t[k]
        adj[w] = out
    j["used_names"] = adj
    json.dump(j, open(OUT / "llm_fill.json", "w"), ensure_ascii=False, indent=1)
    store = text_store.Store()
    n = names_apply(store)
    store.save()
    print("공백 뺀 자리", len(log), "· 바꾼 문서", n)
    for x in log:
        print(" ", x)
    for w in adj:
        print(" ", j["used"][w], "→", adj[w])


def names_apply(store):
    """정해 둔 고칠 꼴(llm_fill.json: LLM 띄운 꼴 'used' → 'used_names')을 글자 그대로인 문서에만 → 바꾼 문서 수"""
    import json
    j = json.load(open(OUT / "llm_fill.json"))
    adj = j["used_names"]
    n = 0
    for d in DOCS:
        t = store.text(d)
        new = t
        for w in sorted(adj, key=len, reverse=True):
            new = new.replace(j["used"][w], adj[w])
        if "".join(KEEP.findall(new)) != "".join(KEEP.findall(t)):
            print("글자 달라짐 — 안 바꿈", d)
            continue
        if new != t:
            store.set_text(d, new)
            n += 1
    return n


NARROW = re.compile(r"[가-힣]{7,}")


def narrow(store=None):
    import text_store
    own = store is None
    if own:
        store = text_store.Store()
    T = store.T
    done = 0
    for d in DOCS:
        pages = store.pages(d)
        pdf = pymupdf.open(DATA / "docs" / f"{T[d]}.pdf")
        for p in sorted(pages):
            S, G = [], []
            for b in pdf[p - 1].get_text("rawdict")["blocks"]:
                for l in b.get("lines", []):
                    ch = [c for s in l["spans"] for c in s["chars"] if c["c"].strip()]
                    for k, c in enumerate(ch):
                        size = (c["bbox"][3] - c["bbox"][1]) or 10
                        S.append(c["c"])
                        G.append((c["origin"][0] - ch[k - 1]["bbox"][2]) / size if k else 1.0)
            S = "".join(S)

            def one(m):
                w = m.group(0)
                i = S.find(w)
                if i < 0 or S.find(w, i + 1) >= 0:
                    return w
                g = G[i + 1:i + len(w)]
                big = [x for x in g if 0.05 <= x <= THR]
                small = [x for x in g if x < 0.03]
                if not big or len(big) + len(small) != len(g) or len(small) < len(big):
                    return w
                out = "".join((" " if k and 0.05 <= G[i + k] else "") + w[k] for k in range(len(w)))
                print(" ", d, f"p.{p}", w, "→", out)
                return out
            new = NARROW.sub(one, pages[p])
            if new != pages[p] and "".join(KEEP.findall(new)) == "".join(KEEP.findall(pages[p])):
                pages[p] = new
                done += 1
    if own:
        store.save()
    print("바꾼 쪽", done)


if __name__ == "__main__":
    {"llm": llm_fill, "names": names, "narrow": narrow}.get(sys.argv[1] if sys.argv[1:] else "", main)()
