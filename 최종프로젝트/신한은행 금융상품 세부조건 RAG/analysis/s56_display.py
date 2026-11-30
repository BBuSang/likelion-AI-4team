"""근거 화면용 글(display) — 검색·LLM 글(embed_text)은 그대로 두고 화면에 보여 줄 글만 원문 PDF 처럼 다듬음 (LLM 없음)
1) 표형 상품설명서의 '구분 | 내용' 틀: 행마다 섹션(검색 단위)으로 나뉜 것을 화면에서는 2칸 표로 다시 묶음
   (행 이름 = 섹션 이름, 내용 = 섹션 본문. 한 섹션 안에 행 이름 사전(s5_row_labels)의 이름이 또 나오면 새 행 — '인용출처 / 연계·제휴서비스')
   틀 앞 섹션이 '구분 / 내용' 두 줄로 끝나면 그 두 줄을 표 머리글로
2) 줄바꿈: PDF 에서 한 문단(같은 글 상자)의 줄이 폭 때문에 바뀐 자리(앞 줄이 상자 오른쪽 끝까지 차고 다음 줄이 바로 아래에서 시작)인데 추출 글에서 줄이 나뉜 채 남은 곳을 이음
   (s6 는 짧은 줄·제목처럼 보이는 줄은 잇지 않음 — '• 본인의 / 신용상태가 개선 / 되었다고'). 문장 끝·글머리 기호로 시작하는 줄은 잇지 않음,
   공백 여부는 s6 와 같은 판단(다른 문서의 어절 횟수 + Kiwi)
3) md 표는 HTML 표로 (s54 — 화면용 HTML·PDF 보고 정한 병합 칸·자동 추정)
4) PDF 2칸 표(행 이름 | 값): 행 이름 줄 다음이 PDF 값으로 시작하면 2칸 표로 (줄 끝·중간에 붙은 행 이름은 떼어 냄, 쪽 넘김으로 나뉜 행은 합침,
   PDF 글 줄마다 행이 된 표는 이웃 행 이름을 합쳐 봄) — 투자설명서 공모개요·영문 설명서·'용어 / 설명'
5) 규칙으로 안 되는 표·서식은 data/display/display_manual.json (PDF 보고 직접, 글자 같아야 함)
6) 그래도 화면에서 표가 아닌 PDF 표(본문 쪽 PDF 표 전부를 후보로 — 이미 표인 것은 일반 줄에서 안 찾아짐)는 PDF 칸 좌표(s55)로: 화면 글에서 글자가 정확히 같은
   연속 줄을 찾아 HTML 표로 (표 일부만 있는 묶음은 그 행만 + 머리글 행). 칸 글은 화면 글에서 가져옴
글자 검사: 화면 글의 글자(한글·숫자·영문)가 섹션 글과 같아야 함 (태그·기호·공백만 다름)
사용: from s56_display import Display;  D = Display();  D.group(sections, doc_id, head) → 화면 글
      python analysis/s56_display.py   # 전체 점검 → data/stage/display/report.csv
"""
import csv
import html as _html
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import s54_md_html as s54  # noqa: E402
import s6_linebreaks as s6  # noqa: E402
from s5_row_labels import GENERIC_SUFFIX, LINE_ONLY, VARIANTS  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
K = re.compile(r"[0-9A-Za-z가-힣]")
ROW = re.compile(r"^\s*\|.*\|\s*$")


def kk(s):
    return "".join(K.findall(unicodedata.normalize("NFC", s or "")))


ONE = {kk(v) for v in VARIANTS if "+" not in v}                 # 행 이름 비교는 한글·숫자·영문만 ('연계•제휴서비스' = '연계·제휴서비스')
TWO = {tuple(kk(x) for x in v.split("+")) for v in VARIANTS if "+" in v}
TWO_J = {"".join(t) for t in TWO}


class Display:
    def __init__(self):
        s54.init()
        docs = {p.stem: [json.loads(l) for l in open(p)] for p in sorted((DATA / "sections").glob("*.jsonl"))}
        self.secs = docs
        self.per, self.total = s6.token_counts(docs)
        self.T = {r["doc_id"]: r for r in csv.DictReader(open(DATA / "meta" / "documents.csv"))}
        self.role = {(r["doc_id"], int(r["page"])): r["role"] for r in csv.DictReader(open(DATA / "meta" / "s3_pages.csv"))}
        self._wraps = {}
        self._ptab = {}
        # 다른 문서에서 하위 섹션 이름으로 나온 것도 행 이름으로 ('연계•제휴서비스' 처럼 사전에 없는 행)
        # 규칙으로 안 되는 표(칸 글 순서가 추출과 다른 표·서식)는 PDF 를 보고 직접 — 원래 줄 묶음과 글자가 같아야 함
        self.manual = defaultdict(list)
        self.cellman = defaultdict(dict)                  # PDF 한 칸이 번호 제목 섹션 여러 개로 나뉜 곳: {seq: (행 이름, 칸 끝 줄)}
        for m in json.load(open(DATA / "display" / "display_manual.json")):
            if m.get("type") == "cell":
                for q in m["seqs"]:
                    self.cellman[m["doc"]][q] = (m["label"], m.get("until", {}).get(str(q)))
                continue
            a = sorted(kk(" ".join(m["find"])))
            b = sorted(kk(_html.unescape(re.sub(r"<[^>]+>", " ", " ".join(m["lines"])))))
            if a != b:
                raise ValueError(f"display_manual 글자 다름: {m['doc']} {m['note']}")
            self.manual[m["doc"]].append(([x.strip() for x in m["find"]], m["lines"]))
        self.names = {kk(x["section"]) for v in docs.values() for x in v if " > " in x["section_path"] and len(kk(x["section"])) <= 16} \
            | ONE | {"연계제휴서비스"}
        self.names -= {kk(x) for x in LINE_ONLY}         # 값 칸에도 흔한 낱말('비과세')은 행 이름으로 안 봄

    # ── PDF 줄바꿈 자리 ──
    def wraps(self, d):
        """PDF 한 글 상자 안에서 줄이 바뀐 자리 (앞 줄 끝 6자, 다음 줄 첫 6자) — 한글·숫자·영문만"""
        if d not in self._wraps:
            import pdf_cache
            out = set()
            f = DATA / "docs" / self.T[d]["file"]
            for pn in range(1, pdf_cache.page_count(f) + 1):
                if self.role.get((d, pn), "body") != "body":
                    continue
                for blk in pdf_cache.lines(f, pn):
                    ls = [(kk(t), bb, sz) for t, bb, sz in blk]
                    ls = [x for x in ls if x[0]]
                    if len(ls) < 2:
                        continue
                    right = max(x[1][2] for x in ls)
                    for (t1, b1, f1), (t2, b2, f2) in zip(ls, ls[1:]):
                        # 폭 때문에 바뀐 줄: 앞 줄이 글 상자 오른쪽 끝까지 차 있고(글자 2개 안), 다음 줄이 바로 아래·비슷한 왼쪽에서 시작
                        # (표 칸이 한 글 상자에 묶여 줄처럼 나오는 경우 '예금과목 / 기업자유예금' 를 빼려고)
                        if b1[2] >= right - 2 * f1 and 0 <= b2[1] - b1[3] < 0.8 * f1 and b2[0] <= b1[0] + 3 * f1 \
                                and (b1[2] - b1[0]) > 8 * f1:
                            out.add((t1[-6:], t2[:6]))
            self._wraps[d] = out
        return self._wraps[d]

    def join_lines(self, lines, d):
        """PDF 에서 줄이 폭 때문에 바뀐 자리만 이음 (표 줄·HTML 줄·문장 끝·글머리 시작은 안 이음)"""
        wr = self.wraps(d)
        cnt = self.total - self.per.get(d, Counter())
        out = []
        for l in lines:
            if out and l.strip() and out[-1].strip() and not ROW.match(l) and not ROW.match(out[-1]) \
                    and not l.lstrip().startswith("<") and not out[-1].lstrip().startswith("<") \
                    and (kk(out[-1])[-6:], kk(l)[:6]) in wr and not s6.SENT_END.search(out[-1]) and not s6.MARKER.match(l.strip()):
                prev = out[-1].rstrip()
                glue = s6.glue(prev, l.strip(), False, cnt) if re.search(r"[가-힣]$", prev) and re.match(r"^[가-힣]", l.strip()) else False
                out[-1] = prev + ("" if glue else " ") + l.strip()
            else:
                out.append(l)
        return out

    # ── 틀 섹션 ──
    @staticmethod
    def is_frame(s):
        """표형 설명서 '구분 | 내용' 틀의 행 섹션: '2. 거래조건 > 가입대상' 처럼 큰 제목 아래, 또는 큰 제목 없이 행 이름이 바로 섹션인 문서
        ('가입대상', '예금과목' … — 행 이름 사전·일반 행 이름 꼴)"""
        if not s["split_rule"].startswith("table") or s["section_path"] == "(머리말)":
            return False
        if s["section_path"].count(" > ") == 1:
            return True
        n = kk(s["section"])
        return s["section_path"].count(" > ") == 0 and (n in ONE or n in TWO_J or bool(GENERIC_SUFFIX.match(n)))

    @staticmethod
    def split_label(s):
        """섹션 글 → (행 이름 줄 수, 본문 줄). 행 이름이 PDF 에서 두 줄로 나뉜 경우('원금 및 / 이자지급제한')까지"""
        L = s["text"].split("\n")
        want, acc, k = s54.norm(s["section"]), "", 0
        while k < len(L) and len(acc) < len(want):
            acc += s54.norm(L[k])
            k += 1
            if acc == want:
                return k, L[k:]
            if not want.startswith(acc):
                break
        return 0, L

    def rows(self, s):  # noqa: C901
        """틀 섹션 → [(행 이름, 본문 줄)] — 본문 안에 행 이름 사전의 이름이 따로 한 줄(또는 두 줄)로 나오면 새 행"""
        k, body = self.split_label(s)
        label = " ".join(x.strip() for x in s["text"].split("\n")[:k]) if k else re.sub(r"\s*\(p\.\d+\)$", "", s["section"])   # 쪽으로 나뉜 행 '비과세 (p.7)' → '비과세'
        # 행 이름 칸의 기준일 줄 '(2026.09.11' · '현재, 세전)' 은 행 이름에 붙임 (PDF 에서 행 이름 칸 안에 있음)
        while body and re.match(r"^\s*(\(?\s*\d{4}\s*[.\-]\s*\d{1,2}(\s*[.\-]\s*\d{1,2})?\.?\s*(현재)?[,\s]*(세전)?\)?|현재\s*,?\s*세전\s*\)?|\(\s*%\s*\))\s*$", body[0]):
            label += " " + body[0].strip()
            body = body[1:]
        out, cur = [], [label, []]
        i = 0
        while i < len(body):
            x = body[i].strip()
            n = kk(x)
            nx = kk(body[i + 1]) if i + 1 < len(body) else ""
            if cur[1] and n in self.names and len(n) <= 14 and i + 1 < len(body):
                out.append(cur)
                cur = [x, []]
            elif cur[1] and (n, nx) in TWO and i + 2 < len(body):
                out.append(cur)
                cur = [x + " " + body[i + 1].strip(), []]
                i += 1
            else:
                cur[1].append(body[i])
            i += 1
        out.append(cur)
        return out

    HEAD1 = {"구분", "항목", "용어", "종류", "대상", "Classification", "Amount", "금액", "기간", "통화", "유형"}
    HEADS = {("구분", "내용"), ("항목", "내용"), ("구분", "부담하게되는금액"), ("Classification", "Details"), ("용어", "설명"), ("구분", "우대내용")}
    STOP = re.compile(r"^\s*(\d{1,2}\s*\.\s*\S|\d{1,2}\s+[가-힣]|[IVX]+\.|<|\[|【)")

    def is_label(self, x, nxt, prev_has_value, d=None):
        """행 이름 줄: 틀 행 이름·사전에 있거나, (모르는 이름은) 짧고(12자 안) 숫자·기호·문장 끝이 없고 앞 행에 값이 이미 있을 때"""
        n = kk(x)
        if not n or not nxt.strip() or ROW.match(x):
            return False
        if n in self.names and len(n) <= 16:
            return True
        if d and n in self.pdf_labels(d)[0]:
            return True                                   # 이 문서 PDF 표의 첫 열 칸 글
        # 모르는 이름은 머리글 바로 다음 첫 행만 (값 줄을 행 이름으로 잘못 보는 것 막기 — 추출에서 행 이름이 앞 값에 붙은 곳 'D044 원금비보장형')
        return prev_has_value == "first" and len(n) <= 14 and not re.search(r"[0-9%:：,.~]", x) and not s6.SENT_END.search(x) \
            and not s6.MARKER.match(x.strip())

    def label_blocks(self, L, d):
        """섹션 글 안 '구분 / 내용' 같은 머리글 두 줄 뒤에 '행 이름 줄 + 값 줄'이 이어지는 묶음 → 2칸 HTML 표 한 줄
        행 이름: 다른 문서에서 틀 행(섹션) 이름으로 나온 것·행 이름 사전 (모르는 이름이면 앞 행 값으로 둠 — 글자는 그대로)"""
        out, i = [], 0
        while i < len(L):
            a = L[i].strip()
            b = L[i + 1].strip() if i + 1 < len(L) else ""
            heads_here = (re.sub(r"\s", "", a), re.sub(r"\s", "", b)) in {(x, y) for x, y in self.HEADS} or (kk(a), kk(b)) in self.pdf_labels(d)[1]
            self.pdf_labels(d)
            cont = None if heads_here else self._lab2head.get(d, {}).get(kk(a))   # 머리글은 앞 묶음에 있고 행만 이어진 표 ('용어 / 설명' 다음 쪽)
            if heads_here or cont:
                rows, j = [], (i + 2 if heads_here else i)
                while j < len(L):
                    x = L[j]
                    nxt = L[j + 1] if j + 1 < len(L) else ""
                    if ROW.match(x) and not rows:
                        break
                    if self.STOP.match(x) and not ROW.match(x):
                        break
                    if self.is_label(x, nxt, "first" if not rows else bool(rows[-1][1]), d):
                        rows.append([x.strip(), []])
                    elif rows:
                        rows[-1][1].append(x)
                    else:
                        break
                    j += 1
                if cont and (len(rows) < 2 or any(self._lab2head[d].get(kk(r[0])) != cont for r in rows)):
                    rows = []                             # 이어진 표: 같은 PDF 표의 행 이름이 2개 이상일 때만
                if len(rows) >= 1 and (len(rows) >= 2 or j == len(L)):
                    out.append(("TABLE", [a, b] if heads_here else [x.strip() for x in cont], rows))
                    i = j
                    continue
            out.append(L[i])
            i += 1
        return out

    def pdf_tables(self, d):
        """문서의 PDF 표 → [(칸 글 g, 병합 span)] (s55 의 칸 좌표·병합 계산)"""
        if d not in self._ptab:
            import pdf_cache                              # find_tables·칸 계산은 쪽마다 한 번 (data/stage/pdf_cache)
            out = []
            f = DATA / "docs" / self.T[d]["file"]
            for pn in range(1, pdf_cache.page_count(f) + 1):   # 본문 쪽의 PDF 표 전부 (이미 화면에서 표인 것은 일반 줄에서 안 찾아짐)
                if self.role.get((d, pn), "body") != "body":
                    continue
                for tb in pdf_cache.tables(f, pn):
                    if tb["row_count"] < 2 or tb["col_count"] < 2 or tb["grid"] is None:
                        continue
                    g, span = tb["grid"], tb["span"]
                    if len(g[0]) >= 2 and sum(1 for r in g for c in r if c) >= 3:   # 쪽 끝 2×2 표('… / 부가 서비스 | ■ 자동이체') 포함
                        out.append((g, span))
            self._ptab[d] = out
        return self._ptab[d]

    def pdf_labels(self, d):
        """문서의 PDF 2칸 표에서 첫 열 칸 글(행 이름)과 머리글 쌍 — 사전에 없는 행 이름('Classification / Details', '용어 / 설명' 의 용어)"""
        if not hasattr(self, "_plab"):
            self._plab = {}
        if d not in self._plab:
            labs, heads = set(), set()
            self._lab2head = getattr(self, "_lab2head", {})
            l2h = self._lab2head.setdefault(d, {})
            last_head = None
            for g, span in self.pdf_tables(d):
                if len(g[0]) != 2:
                    continue
                if g[0][0] and g[0][1]:
                    heads.add((kk(g[0][0].replace("<br>", " ")), kk(g[0][1].replace("<br>", " "))))
                    if kk(g[0][0]) in self.HEAD1 and len(kk(g[0][1])) <= 8:
                        last_head = (g[0][0], g[0][1])
                    else:
                        last_head = None
                for r in g[1:] if last_head and (g[0][0], g[0][1]) == last_head else g:
                    if r[0] and last_head:
                        l2h[kk(r[0].replace("<br>", " "))] = last_head   # 이 행 이름의 표 머리글 (다음 쪽으로 이어진 표에도)
                for r in g:
                    if r[0] and 0 < len(kk(r[0].replace("<br>", " "))) <= 24:
                        labs.add(kk(r[0].replace("<br>", " ")))
            self._plab[d] = (labs, heads)
        return self._plab[d]

    def pdf_rows(self, d):
        """문서의 PDF 2칸 표 행 → {행 이름(한글·숫자·영문): [값 글]} — 행 이름 칸이 빈 행(병합·다음 쪽으로 이어진 행)은 앞 행 값에 붙임"""
        if not hasattr(self, "_prow"):
            self._prow = {}
        if d not in self._prow:
            rows, edges, prev_last, extra, prev_normal = [], set(), None, [], False
            for g, span in self.pdf_tables(d):
                if len(g[0]) > 2:                         # 빈 열이 많은 표(칸 선이 어긋나 7칸으로 잡힌 2칸 표 '골드키퍼 서비스 | …'): 행마다 글 칸이 2개 이하면 2칸으로
                    ne = [[c for c in r if kk((c or "").replace("<br>", " "))] for r in g]
                    if all(len(r) <= 2 for r in ne) and sum(1 for r in ne if len(r) == 2) >= 0.6 * len(ne) \
                            and all(len(kk(r[0])) <= 10 and not re.search(r"[0-9①-⑳]", r[0]) for r in ne if len(r) == 2):   # 짧은 행 이름 표만 ('①주택청약… 연 0.5%' 같은 우대 표는 PDF 칸 그대로)
                        g = [(r + ["", ""])[:2] if len(r) == 2 else ["", r[0]] if r else ["", ""] for r in ne]
                if len(g[0]) != 2:
                    prev_last, prev_normal = None, False
                    continue
                labs = [kk((r[0] or "").replace("<br>", " ")) for r in g if kk((r[0] or "").replace("<br>", " "))]
                if labs and prev_last:
                    edges.add((prev_last, labs[0]))   # 앞 쪽 표 마지막 행 → 다음 쪽 표 첫 행 (쪽 넘김으로 나뉜 행 이름 '금실물 / 인출방법')
                prev_last = labs[-1] if labs else None
                G = [[kk((x or "").replace("<br>", " ")) for x in r[:2]] for r in g]
                idx = [ri for ri, r in enumerate(G) if r[0]]
                linerow = len(g) >= 6 and len(g) - len(idx) >= 0.4 * len(g)
                if linerow:
                    # PDF 글 줄마다 행이 된 표: 행 이름이 줄로 나뉨('상장' / '여부'), 값은 행 이름 위아래 줄에 걸침 → 이웃 두 행 이름을 합친 이름,
                    # 값은 앞 행 이름 다음 줄부터 뒤 행 이름 앞 줄까지 (값 글 안 어디서 시작하는지로 맞춤 — \x01)
                    for q in range(len(idx) - 1):
                        a, b = idx[q], idx[q + 1]
                        lo = idx[q - 1] + 1 if q > 0 else 0
                        hi = idx[q + 2] if q + 2 < len(idx) else len(G)
                        extra.append([G[a][0] + G[b][0], "\x01" + "".join(G[r][1] for r in range(lo, hi))])
                    if idx and idx[0] == 0 and G[0][1]:       # 쪽 첫 행(앞 쪽에서 이어진 행 '인출방법 | 유한 한도 …'): 보통 행으로, 값은 다음 행 이름 앞까지
                        rows.append([G[0][0], "".join(G[r][1] for r in range(0, idx[1] if len(idx) > 1 else len(G)))])
                    for q in range(len(idx)):                 # 한 줄 행 이름도 같은 방식
                        a = idx[q]
                        lo = idx[q - 1] + 1 if q > 0 else 0
                        hi = idx[q + 1] if q + 1 < len(idx) else len(G)
                        extra.append([G[a][0], "\x01" + "".join(G[r][1] for r in range(lo, hi))])
                for ri, r in enumerate([] if linerow else g):
                    lab, val = (kk((x or "").replace("<br>", " ")) for x in r[:2])
                    if not lab:
                        if rows and val and (ri > 0 or prev_normal):   # 쪽 첫 빈 행은 바로 앞 표가 보통 2칸 표일 때만 앞 행 값에 붙임
                            rows[-1][1] += val
                        continue
                    rows.append([lab, val])
                prev_normal = not linerow
            out = defaultdict(list)
            for lab, val in rows + extra:
                if 2 <= len(lab) <= 60 and len(val) >= 2 and re.search(r"[가-힣A-Za-z]{2}", lab):   # 숫자만인 칸('2,000.01 - 2,500.00')은 행 이름 아님
                    out[lab].append(val)
            self._prow[d] = out
            self._pedge = getattr(self, "_pedge", {})
            self._pedge[d] = edges
        return self._prow[d]

    @staticmethod
    def _k(x):
        return kk(_html.unescape(re.sub(r"<[^>]+>", " ", x)))

    def _label_at(self, L, i, rows):
        """L[i](또는 L[i:i+2] 두 줄)이 PDF 행 이름이고 바로 다음 줄들이 그 행 값으로 시작하면 (줄 수, 값 글)"""
        for n in (1, 2, 3, 4):
            if i + n > len(L) or any(L[j].lstrip().startswith("<") or ROW.match(L[j]) or not L[j].strip() for j in range(i, i + n)):
                return None
            lab = "".join(kk(L[j]) for j in range(i, i + n))
            for val in rows.get(lab, []):
                rest = "".join(self._k(x) for x in L[i + n:i + n + 8])
                v = self._val_from(val, rest, lab)
                if v is not None:
                    return n, v
        return None

    @staticmethod
    def _val_from(val, rest, lab):
        """rest(다음 글)가 이 행 값으로 시작하면 남은 값 글 — \x01 값은 값 글 안 어디서든 (글 줄마다 행이 된 표)"""
        if val.startswith("\x01"):
            w = val[1:]
            key = rest[:10]
            return w[w.find(key):] if len(key) >= 8 and key in w else None
        m = min(8, len(val))
        return val if m >= 2 and rest[:m] == val[:m] and (m >= 4 or len(lab) >= 4) else None

    def split_labels(self, L, rows):
        """줄 끝·중간에 붙은 PDF 행 이름을 따로 줄로 ('실시간 매입(청약 및 납입) 만기' / 'Free installment deposits Contract period 1 year')
        — 행 이름 바로 뒤 글이 PDF 에서 그 행의 값으로 시작할 때만. → [(줄, 원래 줄 번호)]"""
        out = []
        for oi, l in enumerate(L):
            pieces = [l]
            if not (l.lstrip().startswith("<") or ROW.match(l)):
                changed = True
                while changed:
                    changed = False
                    last = pieces[-1]
                    for lab, vals in rows.items():
                        vals = [v for v in vals if not v.startswith("\x01")]   # 줄 중간 자르기는 값이 행 이름 바로 뒤에서 시작하는 표만
                        if len(lab) < 2 or not vals:
                            continue
                        pat = re.compile("[^0-9A-Za-z가-힣]*".join(map(re.escape, lab)))
                        for m in pat.finditer(last):
                            a, b = m.start(), m.end()
                            if a > 0 and (not last[a - 1].isspace() or not kk(last[:a])):
                                continue
                            if a == 0 and not kk(last[b:]):
                                continue                      # 줄 맨 앞이면 같은 줄에 값이 이어질 때만 ('매입통화 원화(KRW)')
                            tail = last[b:] + "".join(L[oi + 1:oi + 4])
                            tk = self._k(tail)
                            if any(self._val_from(v, tk, lab) is not None for v in vals):
                                while b < len(last) and last[b] in ")]）】%":   # 행 이름 끝 닫는 괄호까지 행 이름으로
                                    b += 1
                                pieces[-1:] = [x for x in (last[:a].rstrip(), last[a:b], last[b:].strip()) if x]
                                changed = True
                                break
                        if changed:
                            break
                        # 줄 끝에서 시작해 다음 줄들로 이어지는 행 이름 ('… per month Base interest' / 'rates' / '(as of …)')
                        for a in [m.end() for m in re.finditer(r"\s+", last)]:
                            t = kk(last[a:])
                            if len(t) < 3 or not lab.startswith(t) or t == lab or not kk(last[:a]):
                                continue
                            acc, q = t, oi + 1
                            while q < len(L) and len(acc) < len(lab) and lab.startswith(acc + kk(L[q])):
                                acc += kk(L[q])
                                q += 1
                            if acc == lab and any(self._val_from(v, self._k("".join(L[q:q + 4])), lab) is not None for v in vals):
                                pieces[-1:] = [last[:a].rstrip(), last[a:]]
                                changed = True
                                break
                        if changed:
                            break
            out += [(p, oi) for p in pieces]
        return out

    def pdf_frame(self, L, d):
        """PDF 2칸 표(행 이름 | 값)의 행이 2개 넘게 이어지는 줄 묶음 → ("TABLE", 머리글, 행) 항목 (머리글 없는 표 — 투자설명서 공모개요·영문 설명서)
        행 이름 줄 다음 값 줄이 PDF 값으로 시작해야 행으로 봄, 마지막 행 값은 PDF 값 글자 수만큼"""
        rows = self.pdf_rows(d)
        if not rows or not L:
            return L
        P = self.split_labels(L, rows)
        T = [p for p, _ in P]
        out, i = [], 0
        while i < len(T):
            run, j = [], i
            while j < len(T):
                m = self._label_at(T, j, rows)
                if not m:
                    break
                n, val = m
                lab = " ".join(x.strip() for x in T[j:j + n])
                k, acc, body = j + n, 0, []
                while k < len(T):
                    if body and self._label_at(T, k, rows):
                        break
                    if self.STOP.match(T[k]) and not ROW.match(T[k]) and acc >= 0.9 * len(val):
                        break                             # 제목 줄 (값 글이 아직 덜 나왔으면 '2.75% per annum' 같은 값 줄로 봄)
                    body.append(T[k])
                    acc += len(self._k(T[k]))
                    k += 1
                    if acc >= len(val):
                        while k < len(T) and ROW.match(T[k - 1]) and ROW.match(T[k]):   # md 표 중간에서 끊지 않음
                            body.append(T[k])
                            k += 1
                        while k < len(T) and T[k].strip()[:1] in "-*" and any(x.strip()[:1] == T[k].strip()[:1] for x in body) \
                                and not self._label_at(T, k, rows):   # 값 칸 글머리 줄이 이어지면 (PDF 값 칸이 다음 쪽까지)
                            body.append(T[k])
                            k += 1
                        if kk(lab) in getattr(self, "_sec_names", ()):    # 행 이름이 섹션 이름: 그 섹션 끝까지가 값 (PDF 값 칸이 다음 쪽으로 이어진 행)
                            while k < len(T) and T[k].strip() not in self._sec_starts and not self._label_at(T, k, rows) \
                                    and not self.STOP.match(T[k]):
                                body.append(T[k])
                                k += 1
                        break
                if not body:
                    break
                run.append((lab, body))
                j = k
            # 쪽 넘김으로 행 이름·값이 나뉜 행은 하나로 ('금실물' + '인출방법', '은행이 보' + '유한 한도')
            m2 = []
            for lab, body in run:
                if m2 and (kk(m2[-1][0]), kk(lab)) in self._pedge.get(d, ()) and not s6.SENT_END.search(m2[-1][1][-1]) \
                        and re.search(r"[가-힣]$", m2[-1][1][-1].rstrip()) and re.match(r"^[가-힣]", body[0].strip()):
                    pl, pb = m2.pop()
                    m2.append((pl + " " + lab, pb[:-1] + [pb[-1].rstrip() + body[0].strip()] + body[1:]))
                else:
                    m2.append((lab, body))
            run = self.merge_split_labels(m2, rows)
            single = len(run) == 1 and len(run[0][1]) >= 1 and len(kk(run[0][0])) >= 2 and P[i][1] is not None \
                and sum(1 for _, oi in P if oi == P[i][1]) == 1 and len("".join(kk(x) for x in run[0][1])) >= 15
            if len(run) >= 2 or single:                   # 한 행만 이 묶음에 있는 표 ('부가 서비스 | ■ 자동이체 서비스 …')
                hd = None
                if len(out) >= 2 and all(isinstance(x[1], int) for x in out[-2:]) and \
                        (re.sub(r"\s", "", out[-2][0]), re.sub(r"\s", "", out[-1][0])) in self.HEADS:   # 바로 앞 '구분 / 내용' 두 줄은 머리글 행
                    hd = [x.strip() for x in [out.pop()[0], out.pop()[0]][::-1]]
                out.append((("TABLE", hd, run), None))
                i = j
            else:
                out.append(P[i])
                i += 1
        # 표에 안 들어간 조각은 원래 줄로 다시 이음 (조각이 모두 남았으면 원래 줄 그대로)
        total = Counter(oi for _, oi in P)
        res = []
        for t, oi in out:
            if res and oi is not None and res[-1][1] == oi and isinstance(t, str):
                res[-1] = (res[-1][0] + " " + t, oi, res[-1][2] + 1)
            else:
                res.append((t, oi, 1))
        return [L[oi] if oi is not None and n == total[oi] else t for t, oi, n in res]

    def pdf_inject(self, lines, d):
        """일반 줄 묶음 가운데 남은 PDF 표와 글자가 정확히 같은 연속 줄을 그 표(HTML)로 — 표 전체가 없으면 연속된 행 일부(2행+)라도
        (묶음 여러 개에 걸친 표: 묶음마다 자기 행만, 머리글 행은 다시 붙임). 칸 글은 화면 글에서 가져옴"""
        import s55_pdf_tables as s55
        tabs = self.pdf_tables(d)
        if not tabs or not lines:
            return lines
        plain = [l if not l.lstrip().startswith("<") and not ROW.match(l) else "\x00" for l in lines]
        for g0, span in tabs:
            R = len(g0)
            g = [[c.replace("<br>", "\n") if c else c for c in r] for r in g0]   # 칸 안 글머리 줄바꿈 표시(<br>)는 글자 비교에서 뺌
            if sum(1 for r in g if sum(1 for c in r if c and len(kk(c)) >= 2) >= 2) < 2:
                continue                                  # 글 칸이 둘 이상인 행이 2개 미만: 표가 아닌 상자(머리 띠 '2 / 금리 등 …')
            if len(g[0]) == 2 and R >= 6 and sum(1 for r in g if not kk(r[0] or "")) >= 0.4 * R:
                continue                                  # PDF 글 줄마다 행이 된 2칸 표(행 이름 칸이 대부분 빈 칸) — 2칸 틀(pdf_frame)로
            done = False
            for r0 in range(R):
                for r1 in range(R, r0 + 1, -1):           # 긴 묶음부터
                    rows = list(range(r0, r1))
                    if len(g[0]) == 2 and not kk(g[r0][0] or "") and span[r0][0] is not None:
                        continue                          # 행 이름 칸이 빈 행(앞 행에서 이어진 값)으로 시작하는 범위는 뺌
                    if any(span[r][c] and span[r][c][0] > 1 and r + span[r][c][0] > r1 for r in rows for c in range(len(g[0]))):
                        continue                          # 행 병합이 잘리는 범위는 뺌
                    if any(not any(kk(g[r][c] or "") for r in rows) and not any(span[r][c] is None for r in rows) for c in range(len(g[0]))):
                        continue                          # 고른 행에서 한 열이 통째로 빈 칸: 다른 묶음에 있는 행 이름 열의 조각
                    target = "".join(kk(c) for r in rows for c in g[r] if c)
                    if len(target) < 6:
                        continue
                    hit = None
                    st = 0                                # HTML·md 표 줄(\x00)을 넘지 않게 그 사이 구간에서만 찾음
                    for en in [k for k, x in enumerate(plain) if x == "\x00"] + [len(plain)]:
                        h0 = s55.find_span(plain[st:en], target) if en - st > 0 else None
                        if h0:
                            hit = (st + h0[0], st + h0[1])
                            break
                        st = en + 1
                    if not hit:
                        continue
                    a, b = hit
                    g2 = self.text_cells([g[r] for r in rows], "\n".join(lines[a:b]))
                    if g2 is None:
                        continue
                    sp = [span[r] for r in rows]
                    head = 1 if r0 == 0 and (kk(g[0][0] or "") in self.HEAD1 or all(c and len(kk(c)) <= 8 for c in g[0] if c is not None)) else 0
                    if r0 > 0 and all(c and len(kk(c)) <= 20 for c in g[0] if c is not None) \
                            and (kk(g[0][0]) in self.HEAD1 or all(len(kk(c)) <= 6 for c in g[0] if c)):   # 머리글 행 다시 붙임 (자료 행이면 안 붙임)
                        g2, sp, head = [g0[0]] + g2, [span[0]] + sp, 1
                    h = s54.render(g2, sp, head)[0]
                    lines = lines[:a] + [h] + lines[b:]
                    plain = plain[:a] + ["\x00"] + plain[b:]
                    done = True
                    break
                if done:
                    break
        return lines

    @staticmethod
    def text_cells(g, seg):
        """s55.text_cells 와 같되 칸 앞뒤 기호(○ ※ - [ ] ( ) % .)까지 칸 글로 — 칸 글자(한글·숫자·영문)는 화면 글에서 이어서 나오는 자리"""
        S = seg
        idx = [i for i, ch in enumerate(S) if K.match(ch)]
        ks = "".join(S[i] for i in idx)
        used, spans = [], []
        for row in g:
            o = []
            for c in row:
                t = kk(c)
                if not t:
                    o.append(None)
                    continue
                pos, st = -1, 0
                while True:
                    pos = ks.find(t, st)
                    if pos < 0 or not any(a <= pos < b for a, b in used):
                        break
                    st = pos + 1
                if pos < 0:
                    return None
                used.append((pos, pos + len(t)))
                o.append([idx[pos], idx[pos + len(t) - 1] + 1])
            spans.append(o)
        flat = sorted(x for r in spans for x in r if x)
        owned = set()
        for a, b in flat:
            owned.update(range(a, b))
        for x in flat:                                    # 뒤: 붙어 있는 기호 (공백·줄바꿈 전까지)
            while x[1] < len(S) and x[1] not in owned and not K.match(S[x[1]]) and not S[x[1]].isspace():
                owned.add(x[1])
                x[1] += 1
        for x in flat:                                    # 앞: 같은 줄의 기호·공백 (다른 칸 글이나 줄 시작 전까지)
            while x[0] > 0 and (x[0] - 1) not in owned and not K.match(S[x[0] - 1]) and S[x[0] - 1] != "\n":
                x[0] -= 1
                owned.add(x[0])
        out = []
        for r in spans:
            o = []
            for x in r:
                if not x:
                    o.append("")
                    continue
                piece = S[x[0]:x[1]].strip()
                piece = re.sub(r"\s*\n\s*(?=[□■▪•※\-ㆍ·①-⑳*◦○▶☞♦\[])", "<br>", piece)
                o.append(re.sub(r"\s*\n\s*", " ", piece).replace("|", "｜").strip())
            out.append(o)
        return out

    def expand_row(self, lab, body, d):
        """틀 행 값 안에 PDF 의 다음 행(행 이름 + 그 값)이 섞여 있으면 행을 나눔 ('… 연 0.20% / 만기후이자율 (2026.09.01현재, 세전) / ○ 만기후 …')"""
        rows = self.pdf_rows(d)
        if not rows or not body:
            return [(lab, body)]
        P = self.split_labels(body, rows)
        T = [p for p, _ in P]
        out, j = [[lab, []]], 0
        while j < len(T):
            m = self._label_at(T, j, rows) if out[-1][1] else None
            if m and kk(" ".join(T[j:j + m[0]])) != kk(out[-1][0]):
                out.append([" ".join(x.strip() for x in T[j:j + m[0]]), []])
                j += m[0]
                continue
            out[-1][1].append(T[j])
            j += 1
        if len(out) == 1:
            return [(lab, body)]
        return self.merge_split_labels(out, rows)

    def merge_split_labels(self, out, rows):
        """PDF 에서 두 줄로 나뉜 행 이름('자료열람' / '요구권')이 두 행으로 나뉘었으면 한 행으로 (합친 이름이 PDF 행 이름·다른 문서 행 이름)"""
        res = []
        for a, b in out:
            if res and ((kk(res[-1][0]) + kk(a)) in rows or (kk(res[-1][0]) + kk(a)) in self.names):
                res[-1] = (res[-1][0] + " " + a, list(res[-1][1]) + list(b))
            else:
                res.append((a, list(b)))
        return res

    def cell_owner(self, d):
        """투자설명서처럼 PDF 2칸 표의 한 칸('부가 서비스')이 섹션 여러 개로 나뉜 문서: 행 이름 섹션 뒤 '■'·'-' 로 시작하는 섹션은 그 칸의 값
        → {seq: (행 이름 섹션 seq, 행 이름 글, 행 이름 줄 수)}. 행 이름 섹션 = 글 전체가 행 이름(다른 문서 섹션 이름·PDF 행 이름)이거나
        첫 1~3줄이 이 문서 PDF 2칸 표 행 이름"""
        if not hasattr(self, "_own"):
            self._own = {}
        if d in self._own:
            return self._own[d]
        pdf = set(self.pdf_rows(d)) | self.pdf_labels(d)[0]
        frag = self.pdf_labels(d)[0]

        fam = self.T[d]["title"].endswith("투자설명서") and "간이" not in self.T[d]["title"]
        if fam:                                           # 같은 꼴 투자설명서(간이 제외)의 PDF 행 이름도 (PDF 표 찾기가 놓친 쪽 — D197 '부가 서비스')
            for d2, r2 in self.T.items():
                if d2 != d and r2["title"].endswith("투자설명서") and "간이" not in r2["title"]:
                    pdf |= set(self.pdf_rows(d2)) | self.pdf_labels(d2)[0]

        def is_pdf(k):                                    # 이 문서 PDF 2칸 표 행 이름 (줄로 나뉜 행 이름 '부가' + '서비스' 포함)
            return k in pdf or any(k[:i] in frag and k[i:] in frag for i in range(1, len(k)))
        own, cur = {}, None
        for s in self.secs.get(d, []):
            if s.get("is_boilerplate") or self.is_frame(s):
                cur = None
                continue
            L = [x for x in s["text"].split("\n") if x.strip()]
            parent = s["section_path"].rsplit(" > ", 1)[0]
            lab = None
            for n in ([len(L)] if len(L) <= 3 else []) + [3, 2, 1]:     # 글 전체가 행 이름인 경우 먼저, 그다음 긴 행 이름부터
                k = "".join(kk(x) for x in L[:n])
                heading = re.search(r"[\d(（]", L[0]) if L else True     # '(2)모집방법(거래방법)' 같은 제목은 아님
                if n and len(L) >= n and 2 <= len(k) <= 20 and not re.match(r"^\s*[■\-•※*]", L[0]) \
                        and is_pdf(k) and not heading:     # 번호 제목('7 부가서비스')과 같은 이름은 PDF 표 행 이름일 때만
                    lab = (s["seq"], " ".join(x.strip() for x in L[:n]), n)
                    break
            if lab and " > " in s["section_path"]:
                cur = (lab, parent)
                own[s["seq"]] = lab
            elif cur and parent == cur[1] and L and re.match(r"^\s*[■\-]", L[0]):
                own[s["seq"]] = cur[0]
            else:
                cur = None
                # 섹션 끝 줄이 행 이름('… 구조임 / 부가 서비스')이고 다음 섹션이 '■' 로 시작 → 그 행 이름 칸 (행 이름 줄은 앞 섹션 끝에 있음)
                for n in (2, 1):
                    k = "".join(kk(x) for x in L[-n:]) if len(L) > n else ""
                    if 2 <= len(k) <= 20 and is_pdf(k) and not re.search(r"[\d(（■\-•※*]", L[-n]):
                        cur = ((s["seq"], " ".join(x.strip() for x in L[-n:]), -n), parent)
                        break
        # 값 섹션이 하나도 없는 행 이름 섹션(값이 섹션 안에 있는 것 포함)은 뺌 — 섹션 하나짜리 행은 기존 규칙으로
        has = {v[0] for k, v in own.items() if k != v[0]}
        self._own[d] = {k: v for k, v in own.items() if v[0] in has}
        for k, v in own.items():
            if v[2] < 0:
                self._own[d][v[0]] = v                    # 행 이름 줄이 끝에 있는 앞 섹션
        return self._own[d]

    def join_br(self, text, d):
        """표 칸 안 '<br>' 로 나뉜 줄도 PDF 에서 폭 때문에 바뀐 자리면 이음 ('Multiple 외화정기<br>예금 최근 3개월', '대출만기<br>까지')"""
        wr = self.wraps(d)
        cnt = self.total - self.per.get(d, Counter())

        def fix(m):
            parts = m.group(0).split("<br>")
            out = [parts[0]]
            for b in parts[1:]:
                a = out[-1]
                if (kk(_html.unescape(a))[-6:], kk(_html.unescape(b))[:6]) in wr and not s6.SENT_END.search(a.rstrip()) \
                        and not s6.MARKER.match(b.strip()):
                    glue = s6.glue(a.rstrip(), b.strip(), False, cnt) if re.search(r"[가-힣]$", a.rstrip()) and re.match(r"^[가-힣]", b.strip()) else False
                    out[-1] = a.rstrip() + ("" if glue else " ") + b.strip()
                else:
                    out.append(b)
            return "<br>".join(out)
        keep = {x for _, rep in self.manual.get(d, []) for x in rep}   # PDF 보고 직접 만든 표는 그대로
        return "\n".join(l if l in keep else re.sub(r"[^<>\n]+(?:<br>[^<>\n]+)+", fix, l) for l in text.split("\n"))

    def cell(self, lines, d):
        """칸 본문 → HTML (줄바꿈 이음 → md 표는 HTML 표, 나머지 줄은 <br>)"""
        text, _ = s54.convert_text("\n".join(self.pdf_inject(self.join_lines(lines, d), d)), d)
        parts = []
        for l in text.split("\n"):
            if not l.strip():
                continue
            parts.append(l if l.lstrip().startswith("<table") else _html.escape(l.strip(), quote=False))
        return "<br>".join(parts)

    def render_table(self, hdr, rows, d, headrow=False):
        """2칸 틀 표 그리기 (모든 행 찾기 규칙이 함께 씀): 머리글 행 → 행마다 PDF 다음 행이 섞였으면 나누고(expand_row) 행 이름 | 값
        headrow (PDF 행 이름 표): 머리글이 따로 없고 첫 행이 '구분 / 내용' 같은 머리글 쌍이면 그 행을 머리글로"""
        h = "<table>"
        if hdr:
            h += "<tr>" + "".join(f"<th>{_html.escape(x)}</th>" for x in hdr) + "</tr>"
        for ri, (lab, body) in enumerate(rows):
            if ri == 0 and headrow and not hdr and len(body) == 1 and ((kk(lab), kk(body[0])) in self.pdf_labels(d)[1]
                                                          or (re.sub(r"\s", "", lab), re.sub(r"\s", "", body[0])) in self.HEADS):
                h += f"<tr><th>{_html.escape(lab)}</th><th>{_html.escape(body[0].strip())}</th></tr>"
                continue
            for a, b in self.expand_row(lab, body, d):
                h += f"<tr><th>{_html.escape(a)}</th><td>{self.cell(b, d)}</td></tr>"
        return h + "</table>"

    def group(self, secs, d, head=None):
        """청크 묶음(같은 큰 제목의 섹션들) → 화면 글
        2칸 틀 표는 한 곳에서: 아래 행 찾기 규칙이 찾은 (행 이름, 값 줄)을 표 버퍼 하나에 모으고, 일반 글이 나오면 render_table 로 그림
          - 틀 섹션(is_frame·rows): '2. 거래조건 > 가입대상' 처럼 행이 섹션인 표형 설명서
          - 머리글 묶음(label_blocks): 섹션 글 안 '구분 / 내용' 두 줄 뒤 '행 이름 줄 + 값 줄', 머리글이 앞 묶음에 있는 이어진 표
          - PDF 행 이름(pdf_frame): 행 이름 바로 뒤 글이 PDF 그 행 값으로 시작하는 줄 묶음 (줄 끝·중간에 붙은 행 이름은 떼어 냄)
          - 섹션에 걸친 칸(cell_owner): 행 이름 섹션 뒤 '■'·'-' 섹션이 그 칸의 값 (투자설명서 '부가 서비스')
          - 수동 칸(display_manual type cell): 번호 제목 섹션이 PDF 한 칸에 들어가는 곳 (D097)
        일반 줄은 PDF 칸 넣기(pdf_inject) → md 표 HTML(s54) 로"""
        out = [head] if head else []
        tb = {"hdr": None, "rows": [], "kind": None}

        def flush():
            if tb["rows"] or tb["hdr"]:
                out.append(self.render_table(tb["hdr"], tb["rows"], d, tb["kind"] == "pdf"))
            tb["hdr"], tb["rows"], tb["kind"] = None, [], None

        def add(hdr, rows, cont=False, kind="frame"):
            """표 버퍼에 행 넣기 — 새 머리글·다른 규칙(kind)이면 새 표, cont: 같은 행 이름이 이어지면 앞 행 값에 붙임 (섹션으로 나뉜 한 칸)
            kind: frame(틀 섹션·머리글 뒤 틀) · cell(섹션에 걸친 칸·수동 칸) · block(머리글 묶음) · pdf(PDF 행 이름) — block·pdf 는 늘 표 하나"""
            if (tb["rows"] or tb["hdr"]) and (hdr or kind in ("block", "pdf") or (tb["kind"] not in (None, kind) and not (tb["kind"] == "frame" and not tb["rows"]))):
                flush()
            if hdr:
                tb["hdr"] = list(hdr)
            tb["kind"] = kind
            for lab, body in rows:
                if cont and tb["rows"] and kk(tb["rows"][-1][0]) == kk(lab):
                    tb["rows"][-1][1] += list(body)
                else:
                    tb["rows"].append([lab, list(body)])

        def text(lines):
            """일반 글 줄 (PDF 칸 넣기 → md 표 HTML)"""
            if not lines:
                return
            conv = s54.convert_text("\n".join(self.pdf_inject(lines, d)), d)[0].split("\n")
            if any(x.strip() for x in conv):
                flush()
            out.extend(conv)

        def items(L):
            """일반 줄 → 행 찾기 (머리글 묶음 → PDF 행 이름) → 표 버퍼 / 일반 글"""
            buf = []
            for x in self.label_blocks(L, d) + [None]:
                if isinstance(x, str):
                    buf.append(x)
                    continue
                if buf:
                    sub = []
                    for y in self.pdf_frame(buf, d):
                        if isinstance(y, str):
                            sub.append(y)
                        else:
                            text(sub)
                            sub = []
                            add(y[1], y[2], kind="pdf")
                    text(sub)
                    buf = []
                if x is not None:
                    add(x[1], x[2], kind="block")

        pending = []
        self._sec_names = {kk(s["section"]) for s in secs}
        self._sec_starts = {s["text"].split("\n", 1)[0].strip() for s in secs}

        def plain_block():
            """이어진 일반 섹션들의 줄 (섹션 경계를 넘는 표 — 용어 하나가 섹션 하나인 '용어 / 설명' 표)"""
            nonlocal pending
            L, pending = pending, []
            if not L:
                return
            for find, rep in self.manual.get(d, []):        # PDF 보고 직접 만든 표
                n = len(find)
                for q in range(len(L) - n + 1):
                    if [x.strip() for x in L[q:q + n]] == find:
                        L = L[:q] + rep + L[q + n:]
                        break
            hdr = None                                    # 다음이 틀이고 이 섹션이 '구분 / 내용' 두 줄로 끝나면 표 머리글로
            if len(L) >= 2 and re.sub(r"\s", "", L[-2]) == "구분" and re.sub(r"\s", "", L[-1]) == "내용":
                hdr = [L[-2].strip(), L[-1].strip()]
                L = L[:-2]
            items(L)
            if hdr:
                add(hdr, [])

        own = self.cell_owner(d)
        for s in secs:
            L = s["text"].split("\n")
            cm = self.cellman.get(d, {}).get(s["seq"])
            if cm:                                        # 수동 지정 칸: 섹션(칸 끝 줄까지)을 행 이름 칸 값으로, 나머지는 일반 글
                plain_block()
                k = next((i + 1 for i, x in enumerate(L) if cm[1] in x), len(L)) if cm[1] else len(L)
                add(None, [(cm[0], self.join_lines(L[:k], d))], cont=True, kind="cell")
                if k < len(L):
                    flush()
                    pending += self.join_lines(L[k:], d)
                continue
            o = own.get(s["seq"])
            if o and o[2] < 0 and o[0] == s["seq"]:       # 끝 줄이 행 이름인 섹션: 앞은 일반 글, 끝 줄은 이 묶음에 값 섹션이 이어질 때만 행 이름 칸으로
                nxt = [x for x in secs if x["seq"] > s["seq"]]
                if nxt and own.get(nxt[0]["seq"]) == o:
                    plain_block()
                    pending += self.join_lines(L[:o[2]], d)
                    plain_block()
                    flush()
                    add(None, [(o[1], [])], kind="cell")
                    continue
                o = None
            if o:
                plain_block()
                if o[0] == s["seq"] and o[2] > 0:         # 행 이름 섹션: 행 이름 줄 + (있으면) 값 줄
                    k, acc = 0, ""
                    while k < len(L) and len(acc) < len(kk(o[1])):
                        acc += kk(L[k])
                        k += 1
                    add(None, [(" ".join(x.strip() for x in L[:k] if x.strip()), self.join_lines(L[k:], d))], kind="cell")
                else:                                     # 값 섹션 (행 이름 섹션이 앞 묶음에 있으면 화면에서만 행 이름을 다시 붙임)
                    add(None, [(o[1], self.join_lines(L, d))], cont=True, kind="cell")
                continue
            if self.is_frame(s):
                plain_block()
                add(None, self.rows(s))
                continue
            pending += self.join_lines(L, d)
        plain_block()
        flush()
        return self.join_br("\n".join(x for x in out if x is not None), d)


def main():
    """전체 점검: 청크 묶음마다 화면 글을 만들어 글자 보존·남은 줄바꿈·표 수를 셈"""
    D = Display()
    rows = []
    for d, secs in D.secs.items():
        for s in secs:
            if s.get("is_boilerplate"):
                continue
    print("점검은 s10 build 뒤 data/chunks/chunks.jsonl 의 display 로 (s56 check)")


def check():
    D = Display()
    out = DATA / "stage" / "display"
    out.mkdir(parents=True, exist_ok=True)
    C = [json.loads(l) for l in open(DATA / "chunks" / "chunks.jsonl")]
    seen, rows = set(), []
    for c in C:
        key = (c["doc_id"], tuple(c["section_seqs"]))
        if key in seen or "display" not in c:
            continue
        seen.add(key)
        secs = [s for s in D.secs[c["doc_id"]] if s["seq"] in c["section_seqs"] and not s["is_boilerplate"]]
        TAG = re.compile(r"</?(?:table|tr|td|th|br)\b[^>]*>")
        src = kk(re.sub(r"<br\s*/?>", " ", "\n".join(s["text"] for s in secs)))
        disp = c["display"].split("\n", 1)[-1]
        plain = TAG.sub(" ", disp)
        dk = kk(_html.unescape(plain))
        wr = D.wraps(c["doc_id"])
        L = [l for l in re.sub(r"<br>", "\n", disp).split("\n")]
        L = [TAG.sub("\n", l) for l in L]
        L = [x for l in L for x in l.split("\n") if x.strip()]
        left = sum(1 for a, b in zip(L, L[1:]) if (kk(a)[-6:], kk(b)[:6]) in wr and not s6.SENT_END.search(a) and not s6.MARKER.match(b.strip()))
        rows.append({"doc_id": c["doc_id"], "seqs": " ".join(map(str, c["section_seqs"])), "chars_same": int(sorted(src) == sorted(dk)), "lost": len(src) - len(dk) if Counter(dk) <= Counter(src) else -1,
                     "frame_tables": disp.count("<table><tr><th") , "html_tables": disp.count("<table"), "wrap_left": left})
    with open(out / "report.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print("화면 글 묶음", len(rows), "· 글자 다른 묶음", sum(1 for r in rows if not r["chars_same"]),
          "· 표가 있는 묶음", sum(1 for r in rows if r["html_tables"]), "· 남은 PDF 줄바꿈 자리", sum(r["wrap_left"] for r in rows))


if __name__ == "__main__":
    check() if sys.argv[1:] == ["check"] else main()
