"""근거 화면용 표 고르기: 같은 표를 md(지금 데이터)와 HTML(병합 칸) 두 가지로 두고, 안 깨지고 더 잘 보이는 쪽을 고른다
검색·임베딩·LLM 에 넘기는 글은 md 그대로. 고른 HTML 은 화면(근거 문서)에서 그 md 자리에만 바꿔 넣는다 → data/display/html_tables.json
대상: 재추출(text_v2)로 바뀐 본문 쪽
  targets : 대상 쪽 → data/stage/display_html/targets.csv
  run     : 쪽 이미지 + 원문 글자 → 그 쪽의 표만 HTML (rowspan·colspan) → data/stage/display_html/pages/{doc}_p{쪽}.html
  select  : 표마다 짝 찾기·검사·고르기 → data/display/html_tables.json, data/stage/display_html/report.csv
짝 찾기 (HTML 표 하나 ↔ 같은 쪽 md 의 연속된 줄)
  ① md 표: HTML 이 md 표에 없는 글자를 더하지 않고, md 표의 숫자를 모두 담고, 글자 90% 이상 겹침
  ② md 가 표가 아닌 줄로 풀린 곳('항목 줄 + 내용 줄' 2열 표 등): 연속된 줄의 글자 순서가 HTML 표 글자 순서와 똑같음
검사 (둘 다 같은 기준)
  글자  — HTML: 원문 PDF 에 없는 낱말 0 / md: 이미 원문 대조 통과(s40·s44·s45)
  칸 구조 — 행마다 병합을 반영한 칸 수가 같음 (md 는 머리글 칸 수 = 값 줄 칸 수)
  좌표  — 행의 칸들이 PDF 에서도 같은 가로 띠에 있음 (s45 와 같은 방법), 통과한 행 비율
고르기: HTML 이 글자·칸 구조를 통과하고 좌표 통과율이 md 이상(그리고 90% 이상)이며, 다음 중 하나면 HTML
  병합 칸이 있음 / md 쪽이 표가 아닌 줄 / md 칸 구조가 어긋남 / md 좌표 통과율이 더 낮음  — 그 밖에는 md (이미 검증된 데이터 그대로)
"""
import base64
import collections
import csv
import html
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent))
import s40_table_extract as s40  # noqa: E402
import s45_verify_pdf as s45  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
STAGE = DATA / "stage" / "display_html"
PAGES = STAGE / "pages"
OUT = DATA / "display" / "html_tables.json"
SEP = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")
NUM = re.compile(r"\d[\d,.]*%?")
norm = s45.norm
from s2_strip_headers import CHAR_MAP  # noqa: E402
CHARS = str.maketrans(CHAR_MAP)

PROMPT = """아래 [원문 글자]는 이 쪽의 PDF 글자 층을 그대로 뽑은 것입니다. 글자는 정확하지만 표의 칸 배치가 깨져 있습니다.
쪽 이미지를 보고, 이 쪽에 있는 **표만** HTML 로 옮겨 주세요. 표가 아닌 글은 쓰지 않습니다.
- 표마다 <table> … </table> 하나. 머리글 행은 <th>, 나머지는 <td>
- 병합된 칸은 rowspan · colspan 으로 원본과 같은 모양으로 (같은 글을 여러 칸에 반복하지 않음)
- 칸 글은 [원문 글자]에 있는 글자만 쓰고, 모든 글자를 빠짐없이. 칸 안 줄바꿈은 <br>
- 빈칸은 비워 둠. 원문에 없는 머리글('항목','내용' 등)을 새로 만들지 않음
- 다른 태그·속성(style, class 등)과 설명 문장은 쓰지 않음. 표끼리는 빈 줄로 구분"""


def docs():
    return list(csv.DictReader(open(DATA / "meta" / "documents.csv")))


def targets():
    roles = {(r["doc_id"], int(r["page"])): r["role"] for r in csv.DictReader(open(DATA / "meta" / "s3_pages.csv"))}
    STAGE.mkdir(parents=True, exist_ok=True)
    rows = []
    for r in docs():
        a = s40.split_pages((DATA / "text" / f"{r['title']}.txt").read_text())
        b = s40.split_pages((DATA / "text_v2" / f"{r['title']}.txt").read_text())
        rows += [{"doc_id": r["doc_id"], "title": r["title"], "page": p} for p in sorted(b)
                 if a.get(p) != b[p] and roles.get((r["doc_id"], p)) == "body"]
    with open(STAGE / "targets.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["doc_id", "title", "page"])
        w.writeheader()
        w.writerows(rows)
    print(f"대상 {len(rows)}쪽 → {STAGE / 'targets.csv'}")


def load_targets():
    return [(r["doc_id"], r["title"], int(r["page"])) for r in csv.DictReader(open(STAGE / "targets.csv"))]


def run():
    from dotenv import load_dotenv
    from openai import OpenAI
    load_dotenv(ROOT / ".env")
    client, model = OpenAI(), os.environ["CHAT_MODEL"]
    PAGES.mkdir(parents=True, exist_ok=True)
    todo = [t for t in load_targets() if not (PAGES / f"{t[0]}_p{t[2]}.html").exists()]
    print(f"남은 쪽 {len(todo)}", flush=True)

    def one(t):
        d, title, p = t
        page = pymupdf.open(DATA / "docs" / f"{title}.pdf")[p - 1]
        url = "data:image/png;base64," + base64.b64encode(page.get_pixmap(dpi=150).tobytes("png")).decode()
        for a in range(3):
            try:
                r = client.chat.completions.create(model=model, messages=[{"role": "user", "content": [
                    {"type": "text", "text": PROMPT + "\n\n[원문 글자]\n" + page.get_text("text")},
                    {"type": "image_url", "image_url": {"url": url}}]}])
                (PAGES / f"{d}_p{p}.html").write_text(r.choices[0].message.content.strip())
                return
            except Exception as e:  # noqa: BLE001
                print(" 실패", d, p, e, flush=True)
                time.sleep(5 * (a + 1))

    with ThreadPoolExecutor(8) as ex:
        list(ex.map(one, todo))


class Clean(HTMLParser):
    """table/thead/tbody/tr/th/td/br 와 rowspan·colspan(2~30)만 남겨 다시 씀. 글은 escape"""
    OK = {"table", "thead", "tbody", "tr", "th", "td", "br"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.rows, self.cell = [], [], None

    def handle_starttag(self, tag, attrs):
        if tag not in self.OK:
            return
        a = "".join(f' {k}="{int(v)}"' for k, v in attrs if k in ("rowspan", "colspan") and v and v.isdigit() and 1 < int(v) <= 30)
        self.out.append("<br>" if tag == "br" else f"<{tag}{a}>")
        if tag == "tr":
            self.rows.append([])
        elif tag in ("td", "th"):
            self.cell = []
        elif tag == "br" and self.cell is not None:
            self.cell.append(" ")

    def handle_endtag(self, tag):
        if tag in self.OK and tag != "br":
            self.out.append(f"</{tag}>")
        if tag in ("td", "th") and self.cell is not None:
            if self.rows:
                self.rows[-1].append("".join(self.cell))
            self.cell = None

    def handle_data(self, data):
        self.out.append(html.escape(data))
        if self.cell is not None:
            self.cell.append(data)


def parse(raw):
    c = Clean()
    c.feed(raw)
    return "".join(c.out).replace("\n", ""), c.rows


def grid_ok(h):
    """행마다 rowspan·colspan 을 반영한 실제 칸 수가 같아야 함"""
    carry, widths = [], []
    for r in re.findall(r"<tr>(.*?)</tr>", h, re.S):
        new, col = carry[:], 0
        busy = lambda c: c < len(carry) and carry[c] > 0  # noqa: E731
        for a in re.findall(r"<t[hd]([^>]*)>", r):
            while busy(col):
                col += 1
            cs = int((re.search(r'colspan="(\d+)"', a) or [0, 1])[1])
            rs = int((re.search(r'rowspan="(\d+)"', a) or [0, 1])[1])
            for c in range(col, col + cs):
                new += [0] * (c + 1 - len(new))
                new[c] = max(new[c], rs)
            col += cs
        widths.append(max(col, max((j + 1 for j, c in enumerate(carry) if c > 0), default=0)))
        carry = [max(0, c - 1) for c in new]
    return len(set(widths)) <= 1


def coord_rate(ix, rows):
    """좌표 검사 통과율 (판정할 수 있는 행 중)"""
    res = [s45.row_ok(ix, r) for r in rows if sum(1 for c in r if len(norm(c)) >= 2) >= 2]
    res = [x for x in res if x is not None]
    return (sum(res) / len(res)) if res else 1.0, len(res)


def md_regions(text):
    """md 의 표 덩어리: (시작 줄, 끝 줄, 행들)"""
    L = text.split("\n")
    i = 1
    while i < len(L):
        if SEP.match(L[i]) and L[i - 1].strip().startswith("|"):
            j = i + 1
            while j < len(L) and L[j].strip().startswith("|"):
                j += 1
            rows = [[c.strip() for c in x.strip().strip("|").split("|")] for x in [L[i - 1]] + L[i + 1:j] if not SEP.match(x)]
            yield i - 1, j, rows
            i = j
        else:
            i += 1


def line_range(lines, target):
    """글자 순서가 target 과 똑같은 연속된 줄 (2열 표가 '항목 줄 + 내용 줄'로 풀린 곳)"""
    ns = [norm(x.replace("<br>", " ")) for x in lines]
    for a in range(len(lines)):
        if not ns[a] or not target.startswith(ns[a]):
            continue
        acc, b = "", a
        while b < len(lines) and len(acc) < len(target):
            acc += ns[b]
            b += 1
        if acc == target and not any(lines[k].strip().startswith("|") for k in range(a, b)):
            return a, b
    return None


def select():
    title = {r["doc_id"]: r["title"] for r in docs()}
    out, report, stat = collections.defaultdict(list), [], collections.Counter()
    for d, t, p in load_targets():
        f = PAGES / f"{d}_p{p}.html"
        if not f.exists():
            continue
        page = pymupdf.open(DATA / "docs" / f"{t}.pdf")[p - 1]
        compact = norm(page.get_text("text"))
        ix = s45.PageIndex(page)
        md = s40.split_pages((DATA / "text_v2" / f"{t}.txt").read_text())[p]
        L = md.split("\n")
        regions = list(md_regions(md))
        used = set()
        for raw in re.findall(r"<table[^>]*>(?:(?!<table).)*?</table>", f.read_text(), re.S | re.I):
            h, hrows = parse(raw)
            htext = " ".join(c for r in hrows for c in r)
            hn = norm(htext)
            if len(hn) < 4:
                continue
            invented = [w for w in (norm(x) for x in htext.split()) if w and w not in compact]
            hc = collections.Counter(hn)
            # 짝 ① md 표
            pair, kind, md_rows = None, None, None
            for a, b, rows in regions:
                if a in used:
                    continue
                block = "\n".join(L[a:b]).replace("<br>", " ")
                mc = collections.Counter(norm(block))
                nums_ok = {norm(x) for x in NUM.findall(block)} <= {norm(x) for x in NUM.findall(htext)}
                if not (hc - mc) and nums_ok and sum((hc & mc).values()) / len(hn) > 0.9:
                    pair, kind, md_rows = (a, b), "md표", rows
                    break
            # 짝 ② 표가 아닌 줄
            if pair is None:
                r = line_range(L, hn)
                if r:
                    pair, kind = r, "줄"
            if pair is None:
                stat["짝 없음"] += 1
                continue
            h_grid = grid_ok(h)
            h_rate, h_n = coord_rate(ix, [[c for c in r] for r in hrows])
            spans = "span=" in h
            if kind == "md표":
                m_grid = len({len(r) for r in md_rows}) <= 1
                m_rate, _ = coord_rate(ix, md_rows)
            else:
                m_grid, m_rate = True, 0.0
            h_valid = not invented and h_grid and h_rate >= 0.9 and h_rate >= (m_rate if kind == "md표" else 0)
            better = spans or kind == "줄" or not m_grid or m_rate < h_rate
            pick = "html" if h_valid and better else "md"
            stat[f"{kind}→{pick}"] += 1
            report.append({"doc_id": d, "page": p, "kind": kind, "pick": pick, "spans": int(spans), "html_grid": int(h_grid),
                           "html_coord": round(h_rate, 2), "md_grid": int(m_grid), "md_coord": round(m_rate, 2), "invented": len(invented)})
            if pick == "html":
                used.add(pair[0])
                key = norm("\n".join(L[pair[0]:pair[1]]).replace("<br>", " "))
                out[d].append([key, h.translate(CHARS)])   # 글꼴 전용 문자·NUL 은 s2 와 같이 (□·₩·(인)·공백)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    json.dump(out, open(OUT, "w"), ensure_ascii=False)
    with open(STAGE / "report.csv", "w", newline="") as fp:
        w = csv.DictWriter(fp, fieldnames=list(report[0]))
        w.writeheader()
        w.writerows(report)
    print(dict(stat))
    print(f"화면용 HTML 표 {sum(len(v) for v in out.values())}개 (문서 {len(out)}) → {OUT}")


if __name__ == "__main__":
    {"targets": targets, "run": run, "select": select}[sys.argv[1]]()
