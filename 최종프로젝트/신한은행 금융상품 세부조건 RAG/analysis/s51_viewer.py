"""처리한 데이터 보기 페이지 — 청크(근거 화면 글)·공통 조항·용어를 문서별로 넘겨 보고, 원본 PDF 쪽을 옆에 띄움
출력: data/runs/viewer/chunks.html (gitignore — 은행 원문이 들어 있어 로컬에서만 열기)
      데이터를 페이지 안에 넣어서 서버 없이 파일만 열면 됨. PDF 는 ../../docs/ 상대 경로로 엶
화면 글: 청크의 display(s56, 근거 화면에 실제로 보일 글 — 틀 표·줄바꿈·HTML 표), 검색 글(embed_text)과 다를 수 있음
표시: 글꼴 전용 문자(체크박스 등) · 한글 12자+ 붙은 낱말 · 한 글자씩 끊긴 세로 글을 눈에 띄게
      형식 점검(s52, data/stage/format_audit/issues.json)이 있으면 유형별로 거르고 청크마다 유형 배지
사용: python analysis/s51_viewer.py   (데이터를 바꾼 뒤 다시 돌리면 갱신)
"""
import csv
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT = DATA / "runs" / "viewer" / "chunks.html"


def main():
    docs = {r["doc_id"]: r for r in csv.DictReader(open(DATA / "meta" / "documents.csv"))}
    chunks = [json.loads(l) for l in open(DATA / "chunks" / "chunks.jsonl")]
    clauses = [json.loads(l) for l in open(DATA / "chunks" / "clauses.jsonl")]
    gloss = [json.loads(l) for l in open(DATA / "chunks" / "glossary.jsonl")]
    n = Counter(c["doc_id"] for c in chunks)
    D = [{"id": d, "title": r["title"], "file": r["file"], "type": r["doc_type"], "n": n[d]} for d, r in sorted(docs.items()) if n[d]]
    C, seen = [], set()
    for c in chunks:
        g = (c["doc_id"], tuple(c["section_seqs"]))
        disp = c.get("display")
        C.append({"k": c["chunk_key"], "d": c["doc_id"], "s": c["section"], "p": c["page"], "pe": c["page_end"],
                  "t": (disp.split("\n", 1)[-1] if disp and g not in seen else (c["content"] if not disp else "(앞 조각과 같은 화면 글 — 묶음 전체를 한 번에 보여 줌)")),
                  "e": c["embed_text"].split("\n", 1)[-1]})
        seen.add(g)
    L = [{"k": f"조항 {c['clause_id']}", "t": c["embed_text"]} for c in clauses]
    G = [{"k": g.get("term") or g.get("key") or "", "t": g.get("embed_text") or g.get("content") or json.dumps(g, ensure_ascii=False)} for g in gloss]
    af = DATA / "stage" / "format_audit" / "issues.json"   # s52 형식 점검 결과 (없으면 빈 값)
    A = json.load(open(af)) if af.exists() else {"kinds": {}, "issues": {}}
    data = json.dumps({"docs": D, "chunks": C, "clauses": L, "gloss": G, "audit": A}, ensure_ascii=False).replace("</", "<\\/")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(PAGE.replace("/*DATA*/null", data))
    print(f"문서 {len(D)} · 청크 {len(C)} · 공통 조항 {len(L)} · 용어 {len(G)} → {OUT}")


PAGE = r"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>청크 보기</title>
<style>
:root{--bg:#f6f7f9;--panel:#fff;--line:#e3e6ea;--text:#1d2329;--muted:#6b7480;--accent:#2457d6;--accent-soft:#e8eefc;--warn:#fff1c2;--bad:#ffd9d9;--hit:#ffe066}
@media (prefers-color-scheme:dark){:root{--bg:#15181c;--panel:#1d2126;--line:#2e343b;--text:#e6e9ed;--muted:#97a0ab;--accent:#7ea2ff;--accent-soft:#25304a;--warn:#4a3f17;--bad:#5a2626;--hit:#6b5a10}}
*{box-sizing:border-box}html,body{margin:0;height:100%}
body{background:var(--bg);color:var(--text);font:14px/1.6 -apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo","Noto Sans KR",sans-serif;display:grid;grid-template-columns:280px minmax(0,1fr) minmax(0,var(--pdfw,0px));height:100vh}
aside{border-right:1px solid var(--line);background:var(--panel);display:flex;flex-direction:column;min-height:0}
.top{padding:12px;border-bottom:1px solid var(--line);display:grid;gap:8px}
input,select,button{font:inherit;color:inherit;background:var(--bg);border:1px solid var(--line);border-radius:6px;padding:6px 8px}
button{cursor:pointer}button.on{background:var(--accent-soft);border-color:var(--accent);color:var(--accent)}
.list{overflow:auto;flex:1}
.doc{padding:7px 12px;cursor:pointer;border-bottom:1px solid var(--line);display:grid;grid-template-columns:44px 1fr auto;gap:6px;align-items:baseline}
.doc:hover{background:var(--bg)}.doc.sel{background:var(--accent-soft)}
.doc .id{color:var(--muted);font-variant-numeric:tabular-nums;font-size:12px}.doc .n{color:var(--muted);font-size:12px}
.doc .ty{grid-column:2/4;color:var(--muted);font-size:12px;margin-top:-4px}
main{overflow:auto;min-width:0;padding:16px 20px}
h1{font-size:18px;margin:0 0 4px}.sub{color:var(--muted);margin-bottom:12px;display:flex;gap:12px;flex-wrap:wrap;align-items:center}
.legend span{padding:0 4px;border-radius:3px;margin-right:6px;font-size:12px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:8px;margin-bottom:12px}
.card .h{padding:8px 12px;border-bottom:1px solid var(--line);display:flex;gap:10px;align-items:baseline;flex-wrap:wrap}
.card .k{font-weight:600;font-variant-numeric:tabular-nums}.card .s{color:var(--muted);flex:1 1 240px;min-width:0}
#bad,#ty{max-width:100%}#bad{width:100%}
.card .pg{color:var(--accent);cursor:pointer;white-space:nowrap}
.card .b{padding:10px 12px;white-space:pre-wrap;word-break:break-word;overflow-wrap:anywhere}
.card table{border-collapse:collapse;margin:6px 0;white-space:normal;font-size:13px}
.card td,.card th{border:1px solid var(--line);padding:3px 6px;vertical-align:top}.card th{background:var(--bg)}
.tw{overflow-x:auto}
.pua{background:var(--bad);outline:1px solid #d33;border-radius:2px}
.glue{background:var(--warn);border-radius:2px}.vert{background:var(--warn)}
mark{background:var(--hit);color:inherit}
#pdf{border-left:1px solid var(--line);display:flex;flex-direction:column;min-width:0}
#pdf .ph{padding:8px 12px;border-bottom:1px solid var(--line);display:flex;gap:8px;align-items:center;background:var(--panel)}
#pdf iframe{flex:1;border:0;width:100%;background:#888}
.badge{font-size:11px;padding:1px 6px;border-radius:10px;border:1px solid var(--line);color:var(--muted);white-space:nowrap}
.badge.g0{border-color:#d33;color:#d33}.badge.g1{border-color:#b8860b;color:#b8860b}
.ex{padding:6px 12px;border-bottom:1px dashed var(--line);font-size:12px;color:var(--muted)}
.empty{color:var(--muted);padding:40px;text-align:center}
#pdf[hidden]{display:none}
@media (max-width:800px){body{grid-template-columns:1fr;grid-template-rows:40vh 1fr}#pdf{position:fixed;inset:0;z-index:5}}
</style></head><body>
<aside>
 <div class="top">
  <input id="q" placeholder="낱말 검색 (전체 청크)">
  <div style="display:flex;gap:6px;flex-wrap:wrap">
   <select id="ty"><option value="">문서 종류 전체</option></select>
   <select id="bad" title="형식 점검(s52) 유형으로 거르기"><option value="">점검 유형 전체</option></select>
  </div>
  <div style="display:flex;gap:6px"><button id="vc">공통 조항</button><button id="vg">용어</button></div>
 </div>
 <div class="list" id="list"></div>
</aside>
<main id="main"><div class="empty">왼쪽에서 문서를 고르거나 낱말을 검색하세요</div></main>
<section id="pdf" hidden><div class="ph"><b id="pt"></b><span style="flex:1"></span><button id="px">닫기</button></div><iframe id="pf"></iframe></section>
<script>
const DATA=/*DATA*/null;
const $=s=>document.querySelector(s);
const esc=s=>s.replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const PUA=/[\ue000-\uf8ff]/, GLUE=/[가-힣]{12,}/, VERT=/(^|\n)([가-힣]\n){2,}[가-힣](?=\n|$)/;
const AK=DATA.audit.kinds, AI=DATA.audit.issues, GR={'깨짐':0,'띄어쓰기':1,'원문꼴':2};
const okBad=(key)=>{const f=state.bad;if(!f)return true;const h=AI[key];if(!h)return false;
  if(f.startsWith('g:'))return Object.keys(h).some(k=>AK[k][0]==f.slice(2));return !!h[f]};
const byDoc={};DATA.chunks.forEach(c=>(byDoc[c.d]??=[]).push(c));
const docOf=Object.fromEntries(DATA.docs.map(d=>[d.id,d]));
let state={doc:null,q:'',ty:'',bad:'',view:'doc'};
try{Object.assign(state,JSON.parse(localStorage.getItem('chunkview')||'{}'))}catch(e){}
const save=()=>{try{localStorage.setItem('chunkview',JSON.stringify(state))}catch(e){}};

[...new Set(DATA.docs.map(d=>d.type))].sort().forEach(t=>$('#ty').insertAdjacentHTML('beforeend',`<option>${esc(t)}</option>`));

function mark(s,q){ // 이미 escape 된 글에 표시
  s=s.replace(/[\ue000-\uf8ff]/g,c=>`<span class="pua" title="글꼴 전용 문자 U+${c.charCodeAt(0).toString(16).toUpperCase()}">${c}</span>`)
     .replace(/\u0000/g,'<span class="pua" title="NUL">␀</span>')
     .replace(/[가-힣]{12,}/g,w=>`<span class="glue" title="한글 ${w.length}자 붙음">${w}</span>`);
  if(q){const r=new RegExp(q.replace(/[.*+?^${}()|[\]\\]/g,'\\$&'),'g');s=s.replace(/(<[^>]*>)|([^<]+)/g,(m,tag,txt)=>tag||txt.replace(r,x=>`<mark>${x}</mark>`))}
  return s;
}
function render(t,q){ // md 표만 표로, 나머지는 글 그대로
  const ls=t.split('\n'),out=[];let i=0;
  const row=l=>/^\s*\|.*\|\s*$/.test(l), sep=l=>/^\s*\|(\s*:?-{2,}:?\s*\|)+\s*$/.test(l);
  const cells=l=>l.trim().slice(1,-1).split('|').map(c=>mark(esc(c.trim()).replace(/&lt;br\s*\/?&gt;/g,'<br>'),q));
  let buf=[];const flush=()=>{if(buf.length){out.push(mark(esc(buf.join('\n')),q));buf=[]}};
  while(i<ls.length){
    if(/^<table[\s>]/i.test(ls[i].trim())){flush();   // HTML 표 (s54) — 우리 데이터라 그대로 그림
      out.push('<div class="tw">'+ls[i].replace(/(>)([^<]+)(<)/g,(m,a,t,b)=>a+mark(t,q)+b)+'</div>');i++;continue}
    if(row(ls[i])&&i+1<ls.length&&sep(ls[i+1])){flush();
      let h=`<div class="tw"><table><tr>${cells(ls[i]).map(c=>`<th>${c}</th>`).join('')}</tr>`;i+=2;
      while(i<ls.length&&row(ls[i])){h+=`<tr>${cells(ls[i]).map(c=>`<td>${c}</td>`).join('')}</tr>`;i++}
      out.push(h+'</table></div>');continue}
    buf.push(ls[i]);i++}
  flush();
  return out.join('\n').replace(/((?:^|\n)(?:[가-힣]\n){2,}[가-힣])(?=\n|$)/g,m=>`<span class="vert" title="한 글자씩 끊긴 세로 글">${m}</span>`);
}
function card(c,q,showDoc){
  const d=docOf[c.d];const pg=c.p==c.pe?`p.${c.p}`:`p.${c.p}–${c.pe}`;
  return `<div class="card"><div class="h"><span class="k">${esc(c.k)}</span>${showDoc?`<span>${esc(d.title)}</span>`:''}<span class="s">${esc(c.s)}</span>
  ${Object.keys(AI[c.k]||{}).map(k=>`<span class="badge g${GR[AK[k][0]]}" title="${esc(AK[k][1])}">${k}</span>`).join('')}
  <span class="pg" data-d="${c.d}" data-p="${c.p}" title="원본 PDF 열기">${pg} ↗</span></div>${state.bad&&AI[c.k]?`<div class="ex">${Object.entries(AI[c.k]).filter(([k])=>state.bad.startsWith('g:')?AK[k][0]==state.bad.slice(2):k==state.bad).map(([k,v])=>`<b>${k}</b>: ${v.slice(0,4).map(x=>esc(x).replace(/\n/g,'⏎')).join(' ‖ ')}`).join('<br>')}</div>`:''}<div class="b">${render(c.t,q)}</div></div>`;
}
function drawList(){
  const q=state.q;let docs=DATA.docs.filter(d=>!state.ty||d.type==state.ty);
  const cnt=d=>byDoc[d.id].filter(c=>(!q||c.t.includes(q))&&okBad(c.k)).length;
  if(q||state.bad)docs=docs.filter(d=>cnt(d));
  $('#list').innerHTML=docs.map(d=>`<div class="doc${d.id==state.doc&&state.view=='doc'?' sel':''}" data-id="${d.id}"><span class="id">${d.id}</span><span>${esc(d.title)}</span><span class="n">${q||state.bad?cnt(d)+'/':''}${d.n}</span><span class="ty">${esc(d.type)}</span></div>`).join('')||'<div class="empty">없음</div>';
  $('#vc').classList.toggle('on',state.view=='clauses');$('#vg').classList.toggle('on',state.view=='gloss');
}
function drawMain(){
  const q=state.q,m=$('#main');
  if(state.view!='doc'){const arr=state.view=='clauses'?DATA.clauses:DATA.gloss;const xs=arr.filter(x=>(!q||x.t.includes(q)));
    m.innerHTML=`<h1>${state.view=='clauses'?'공통 조항':'용어'}</h1><div class="sub">${xs.length} / ${arr.length}개</div>`+xs.map(x=>`<div class="card"><div class="h"><span class="k">${esc(x.k)}</span></div><div class="b">${render(x.t,q)}</div></div>`).join('');m.scrollTop=0;return}
  if(!state.doc||state.all){if(q||state.bad){const xs=DATA.chunks.filter(c=>(!q||c.t.includes(q))&&okBad(c.k));
      m.innerHTML=`<h1>${q?`“${esc(q)}” 검색`:'점검 유형에 걸린 청크 (전체 문서)'}</h1><div class="sub">청크 ${xs.length}개${xs.length>300?' (앞 300개만 표시 — 왼쪽에서 문서를 고르면 그 문서만)':''}</div>`+xs.slice(0,300).map(c=>card(c,q,true)).join('')}
    else m.innerHTML='<div class="empty">왼쪽에서 문서를 고르거나 낱말을 검색하세요</div>';return}
  const d=docOf[state.doc];const xs=byDoc[d.id].filter(c=>(!q||c.t.includes(q))&&okBad(c.k));
  m.innerHTML=`<h1>${esc(d.title)}</h1><div class="sub"><span>${d.id} · ${esc(d.type)} · 청크 ${q||state.bad?xs.length+' / ':''}${d.n}</span>
   <span class="pg" style="color:var(--accent);cursor:pointer" data-d="${d.id}" data-p="1">원본 PDF ↗</span>
   <span class="legend"><span class="pua">글꼴 전용 문자</span><span class="glue">12자+ 붙음</span><span class="vert">세로 글</span></span></div>`+xs.map(c=>card(c,q,false)).join('');
  m.scrollTop=0;
}
function openPdf(id,p){const d=docOf[id];$('#pdf').hidden=false;document.body.style.setProperty('--pdfw','46vw');
  $('#pt').textContent=`${d.id} ${d.title} · p.${p}`;$('#pf').src=`../../docs/${encodeURIComponent(d.file)}#page=${p}`}
$('#list').onclick=e=>{const el=e.target.closest('.doc');if(!el)return;state.doc=el.dataset.id;state.view='doc';save();drawList();drawMain()};
$('#main').onclick=e=>{const el=e.target.closest('.pg');if(el)openPdf(el.dataset.d,el.dataset.p)};
$('#px').onclick=()=>{$('#pdf').hidden=true;document.body.style.setProperty('--pdfw','0px');$('#pf').src='about:blank'};
let tm;$('#q').oninput=e=>{clearTimeout(tm);tm=setTimeout(()=>{state.q=e.target.value.trim();save();drawList();drawMain()},200)};
$('#ty').onchange=e=>{state.ty=e.target.value;save();drawList()};
$('#bad').onchange=e=>{state.bad=e.target.value;state.doc=null;save();drawList();drawMain()};
{const cnt={};Object.values(AI).forEach(h=>Object.keys(h).forEach(k=>cnt[k]=(cnt[k]||0)+1));
 const sel=$('#bad');['깨짐','띄어쓰기','원문꼴'].forEach(g=>{const ks=Object.keys(AK).filter(k=>AK[k][0]==g&&cnt[k]);if(!ks.length)return;
  sel.insertAdjacentHTML('beforeend',`<option value="g:${g}">[${g}] 전체 · 청크 ${Object.values(AI).filter(h=>Object.keys(h).some(k=>AK[k][0]==g)).length}</option>`);
  ks.forEach(k=>sel.insertAdjacentHTML('beforeend',`<option value="${k}">　${esc(AK[k][1])} · ${cnt[k]}</option>`))});}
$('#vc').onclick=()=>{state.view=state.view=='clauses'?'doc':'clauses';save();drawList();drawMain()};
$('#vg').onclick=()=>{state.view=state.view=='gloss'?'doc':'gloss';save();drawList();drawMain()};
if(typeof state.bad!='string')state.bad='';$('#q').value=state.q;$('#ty').value=state.ty;$('#bad').value=state.bad;if($('#bad').value!=state.bad){state.bad=''}drawList();drawMain();
</script></body></html>"""

if __name__ == "__main__":
    main()
