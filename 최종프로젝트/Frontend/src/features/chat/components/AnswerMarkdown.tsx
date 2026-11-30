// 답변 마크다운 → 화면. LLM 답변이 ### 제목·**굵게**·목록·표로 와서 그대로 보이던 것을 꾸며 보여 줌.
// 라이브러리를 안 쓰는 이유: 토큰 `<PERSON_…>` 이 HTML 태그처럼 보여 마크다운 라이브러리가 지워 버림.
// 안전: React 요소로만 만든다 (HTML 그대로 넣기·링크 만들기 없음). 글 조각 안의 토큰·[근거] 는 MaskedText 가 칩·버튼으로.
import type { ReactNode } from 'react';
import MaskedText from './MaskedText';

interface Props {
  text: string;
  onCite?: (docId: string) => void;
  denied?: string[];
  allowHtmlTable?: boolean; // 금융상품 근거: 서버가 검증한 HTML 표(병합 칸) 한 줄을 표로 그림
}

type Block =
  | { kind: 'h'; level: number; text: string }
  | { kind: 'p'; lines: string[] }
  | { kind: 'list'; items: ListItem[]; ordered: boolean; start: number }
  | { kind: 'quote'; lines: string[] }
  | { kind: 'code'; text: string }
  | { kind: 'table'; head: string[]; rows: string[][] }
  | { kind: 'hr' }
  | { kind: 'html'; src: string };

interface ListItem { text: string; children: ListItem[]; ordered: boolean }

const LIST_RE = /^(\s*)([-*•+]|\d{1,3}[.)])\s+(.*)$/;
// 표 줄 끝에 붙은 근거 표시([PRD-1] 등)는 떼어 보고 마지막 칸에 붙임 (답변이 표 줄 끝에 근거를 다는 경우)
const CITE_TAIL = /\s*((?:\[[A-Z]+-\d+\]\s*)+)$/;
const isRow = (l: string) => /^\s*\|.*\|\s*$/.test(l.replace(CITE_TAIL, ''));
const isSep = (l: string) => /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/.test(l);
const cells = (l: string) => {
  const tail = CITE_TAIL.exec(l)?.[1]?.trim() ?? '';
  const cs = l.replace(CITE_TAIL, '').trim().replace(/^\||\|$/g, '').split('|').map((c) => c.trim());
  if (tail) cs[cs.length - 1] += ' ' + tail;
  return cs;
};

/** 줄 → 블록 */
function parseBlocks(src: string): Block[] {
  const lines = src.replace(/\r\n?/g, '\n').split('\n');
  const out: Block[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i++; continue; }
    if (/^<table[\s>]/i.test(line.trim()) && /<\/table>\s*$/i.test(line)) { out.push({ kind: 'html', src: line.trim() }); i++; continue; }
    if (/^\s*```/.test(line)) {
      const buf: string[] = [];
      i++;
      while (i < lines.length && !/^\s*```/.test(lines[i])) buf.push(lines[i++]);
      i++;
      out.push({ kind: 'code', text: buf.join('\n') });
      continue;
    }
    const h = /^\s*(#{1,6})\s+(.*?)\s*#*\s*$/.exec(line);
    if (h) { out.push({ kind: 'h', level: h[1].length, text: h[2] }); i++; continue; }
    if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) { out.push({ kind: 'hr' }); i++; continue; }
    if (isRow(line) && i + 1 < lines.length && isSep(lines[i + 1])) {
      const head = cells(line);
      const rows: string[][] = [];
      i += 2;
      while (i < lines.length && isRow(lines[i])) {
        if (isSep(lines[i])) { i++; continue; }  // 표 안에 다시 나온 구분선
        const r = cells(lines[i++]);
        if (r.join('|') === head.join('|')) continue;  // 같은 머리글이 다시 나옴 (행마다 표가 따로 잡힌 도식)
        rows.push(r);
      }
      out.push({ kind: 'table', head, rows });
      continue;
    }
    if (/^\s*>/.test(line)) {
      const buf: string[] = [];
      while (i < lines.length && /^\s*>/.test(lines[i])) buf.push(lines[i++].replace(/^\s*>\s?/, ''));
      out.push({ kind: 'quote', lines: buf });
      continue;
    }
    if (LIST_RE.test(line)) {
      const first = LIST_RE.exec(line)!;
      const ordered = /\d/.test(first[2]);
      const root: ListItem[] = [];
      const stack: { indent: number; items: ListItem[] }[] = [{ indent: first[1].length, items: root }];
      while (i < lines.length) {
        const m = LIST_RE.exec(lines[i]);
        if (!m) {
          // 목록 항목의 이어지는 줄 (들여쓴 일반 줄) → 앞 항목에 붙임
          if (lines[i].trim() && /^\s{2,}/.test(lines[i]) && stack[stack.length - 1].items.length) {
            const items = stack[stack.length - 1].items;
            items[items.length - 1].text += '\n' + lines[i].trim();
            i++;
            continue;
          }
          break;
        }
        const indent = m[1].length;
        const item: ListItem = { text: m[3], children: [], ordered: /\d/.test(m[2]) };
        while (stack.length > 1 && indent < stack[stack.length - 1].indent) stack.pop();
        const top = stack[stack.length - 1];
        if (indent > top.indent + 1 && top.items.length) {
          const parent = top.items[top.items.length - 1];
          parent.children.push(item);
          stack.push({ indent, items: parent.children });
        } else {
          top.items.push(item);
        }
        i++;
      }
      out.push({ kind: 'list', items: root, ordered, start: ordered ? parseInt(first[2], 10) || 1 : 1 });
      continue;
    }
    const buf: string[] = [];
    while (i < lines.length && lines[i].trim() && !LIST_RE.test(lines[i]) && !/^\s*(#{1,6}\s|>|```)/.test(lines[i])
           && !(isRow(lines[i]) && i + 1 < lines.length && isSep(lines[i + 1])) && !/^<table[\s>]/i.test(lines[i].trim())) {
      buf.push(lines[i++].trimEnd());
    }
    out.push({ kind: 'p', lines: buf });
  }
  // 머리글이 같은 표가 바로 이어지면 하나로 합침 (근거 문서: 도식의 행마다 표가 따로 잡힌 경우)
  const merged: Block[] = [];
  for (const b of out) {
    const prev = merged[merged.length - 1];
    if (b.kind === 'table' && prev?.kind === 'table' && prev.head.join('|') === b.head.join('|')) prev.rows.push(...b.rows);
    else merged.push(b);
  }
  return merged;
}

const hasTable = (src: string) => {
  const ls = src.split('\n');
  return ls.some((l, j) => isRow(l) && j + 1 < ls.length && isSep(ls[j + 1]));
};

const INLINE_RE = /`([^`]+)`|\*\*(.+?)\*\*|__(.+?)__|\*(?![\s*])(.+?)\*/g;

/** HTML 표 → React 요소. 표·행·칸·줄바꿈 태그와 rowspan·colspan 숫자만 쓰고 나머지 태그·속성은 버림 (innerHTML 안 씀) */
function htmlTable(src: string, key: () => number): ReactNode {
  const doc = new DOMParser().parseFromString(src, 'text/html');
  const TAGS = new Set(['TABLE', 'THEAD', 'TBODY', 'TR', 'TH', 'TD', 'BR']);
  const walk = (n: Node): ReactNode => {
    if (n.nodeType === Node.TEXT_NODE) return n.textContent;
    if (n.nodeType !== Node.ELEMENT_NODE) return null;
    const el = n as Element;
    const kids = Array.from(el.childNodes).map(walk);
    if (!TAGS.has(el.tagName)) return kids;
    if (el.tagName === 'BR') return <br key={key()} />;
    const span = (a: string) => { const v = parseInt(el.getAttribute(a) ?? '', 10); return v > 1 && v <= 30 ? v : undefined; };
    const Tag = el.tagName.toLowerCase() as 'table' | 'thead' | 'tbody' | 'tr' | 'th' | 'td';
    return <Tag key={key()} rowSpan={span('rowspan')} colSpan={span('colspan')}>{kids}</Tag>;
  };
  const table = doc.body.querySelector('table');
  return table ? <div key={key()} className="md-table">{walk(table)}</div> : null;
}

export default function AnswerMarkdown({ text, onCite, denied, allowHtmlTable }: Props) {
  let key = 0;
  const k = () => key++;

  /** 글 한 줄 → 굵게·기울임·코드 + 토큰·근거 */
  const inline = (s: string): ReactNode[] => {
    const out: ReactNode[] = [];
    let last = 0;
    for (const m of s.matchAll(INLINE_RE)) {
      const at = m.index ?? 0;
      if (at > last) out.push(<MaskedText key={k()} text={s.slice(last, at)} onCite={onCite} denied={denied} />);
      if (m[1] !== undefined) out.push(<code key={k()}>{m[1]}</code>);
      else if (m[2] !== undefined || m[3] !== undefined) out.push(<strong key={k()}>{inline(m[2] ?? m[3])}</strong>);
      else out.push(<em key={k()}>{inline(m[4])}</em>);
      last = at + m[0].length;
    }
    if (last < s.length) out.push(<MaskedText key={k()} text={s.slice(last)} onCite={onCite} denied={denied} />);
    return out;
  };

  const withBreaks = (ls: string[]) => ls.flatMap((l, j) => (j ? [<br key={k()} />, ...inline(l)] : inline(l)));
  /** 표 칸: 칸 안 줄바꿈을 <br> 로 적어 둔 경우(근거 문서 md 표) 줄을 나눠 보여 줌 */
  const cell = (c: string) => withBreaks(c.split(/<br\s*\/?>/i));

  const list = (items: ListItem[], ordered: boolean, start = 1): ReactNode => {
    const body = items.map((it) => (
      <li key={k()}>
        {hasTable(it.text) ? blocks(it.text) : withBreaks(it.text.split('\n'))}
        {it.children.length > 0 && list(it.children, it.children[0].ordered)}
      </li>
    ));
    return ordered ? <ol key={k()} start={start}>{body}</ol> : <ul key={k()}>{body}</ul>;
  };

  function blocks(src: string): ReactNode[] {
    return parseBlocks(src).map((b) => {
        switch (b.kind) {
          case 'h': {
            const Tag = (`h${Math.min(Math.max(b.level, 3), 5)}`) as 'h3' | 'h4' | 'h5'; // 답변 안 제목은 h3~h5 (화면 제목보다 작게)
            return <Tag key={k()}>{inline(b.text)}</Tag>;
          }
          case 'p': return <p key={k()}>{withBreaks(b.lines)}</p>;
          case 'list': return list(b.items, b.ordered, b.start);
          case 'quote': return <blockquote key={k()}>{withBreaks(b.lines)}</blockquote>;
          case 'code': return <pre key={k()}><code>{b.text}</code></pre>;
          case 'hr': return <hr key={k()} />;
          case 'html': return allowHtmlTable ? htmlTable(b.src, k) : <p key={k()}>{b.src.replace(/<[^>]+>/g, ' ')}</p>;
          case 'table': {
            // 칸 수 = 머리글·값 줄 중 가장 많은 것 (빈 머리글 '|||' 이나 병합 머리글로 머리글 칸이 적은 표에서 값 열이 빠지지 않게)
            const cols = Array.from({ length: Math.max(b.head.length, ...b.rows.map((r) => r.length)) }, (_, j) => j);
            return (
              <div key={k()} className="md-table">
                <table>
                  {b.head.some((c) => c.trim()) && <thead><tr>{cols.map((j) => <th key={k()}>{cell(b.head[j] ?? '')}</th>)}</tr></thead>}
                  <tbody>{b.rows.map((r) => <tr key={k()}>{cols.map((j) => <td key={k()} className={(r[j] ?? '').length <= 10 ? 'nw' : undefined}>{cell(r[j] ?? '')}</td>)}</tr>)}</tbody>
                </table>
              </div>
            );
          }
        }
      });
  }

  return <div className="md">{blocks(text)}</div>;
}
