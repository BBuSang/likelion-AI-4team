"""쪽 글 묶음 (data/text · data/text_v2 형식: 빈 줄 + '=== p.N ===' + 쪽 글) 읽기·쓰기
고침 단계(s40·s44·s48·s49·s53·s55·s58)는 모두 Store 를 받아 쪽 글을 바꾸는 apply 함수로 씀
  - 각 스크립트 단독 실행: Store(data/text_v2) → apply → 바뀐 문서만 data/text_v2 에 씀 (예전과 같음)
  - s59_text_build: Store(data/text 원래 추출 글) → 모든 단계 apply 를 정한 순서로 → 새 text_v2 (처음부터 다시 만들기)
"""
import copy
import csv
import re
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"
PAGE = re.compile(r"\n\n=== p\.(\d+) ===\n")


def split_pages(text: str) -> dict[int, str]:
    parts = PAGE.split(text)
    return {int(parts[i]): parts[i + 1] for i in range(1, len(parts), 2)}


def join_pages(pages: dict[int, str]) -> str:
    return "".join(f"\n\n=== p.{n} ===\n{t}" for n, t in sorted(pages.items()))


def titles() -> dict[str, str]:
    return {r["doc_id"]: r["title"] for r in csv.DictReader(open(DATA / "meta" / "documents.csv"))}


class Store:
    """문서 제목 → {쪽 번호: 쪽 글}. 읽은 폴더의 글과 달라진 문서만 save 에서 씀"""

    def __init__(self, src=None):
        self.src = Path(src or DATA / "text_v2")
        self.T = titles()
        self._pages, self._orig = {}, {}

    def pages(self, d) -> dict[int, str]:
        """doc_id 의 쪽 글 (고치면 그대로 반영되는 dict)"""
        if d not in self._pages:
            t = (self.src / f"{self.T[d]}.txt").read_text()
            self._orig[d] = t
            self._pages[d] = split_pages(t)
        return self._pages[d]

    def text(self, d) -> str:
        return join_pages(self.pages(d))

    def set_text(self, d, t):
        self.pages(d)
        self._pages[d] = split_pages(t)

    def load_all(self):
        for d in self.T:
            self.pages(d)
        return self

    def copy(self):
        s = Store(self.src)
        s._pages, s._orig = copy.deepcopy(self._pages), dict(self._orig)
        return s

    def save(self, out=None):
        """out(기본: 읽은 폴더)에 씀 — 읽은 폴더에 쓸 때는 바뀐 문서만"""
        out = Path(out or self.src)
        out.mkdir(parents=True, exist_ok=True)
        n = 0
        for d, p in self._pages.items():
            t = join_pages(p)
            if out == self.src and t == self._orig[d]:
                continue
            (out / f"{self.T[d]}.txt").write_text(t)
            n += 1
        return n
