// 마이페이지: 내 정보(DB 값), 비밀번호 바꾸기, 내 실명 보기 기록
import { useCallback, useEffect, useRef, useState } from 'react';
import type { FormEvent, PointerEvent } from 'react';
import { Pencil } from 'lucide-react';
import apiClient from '@/shared/api/client';
import * as authApi from '@/features/auth/api/auth.api';
import type { UserResponse } from '@/features/auth/types/auth.types';
import { errMsg, fmtTime } from '@/shared/utils/error';
import { useAuth } from '@/shared/contexts/AuthContext';
import Avatar from '@/shared/components/Avatar';
import { AVATARS } from '@/shared/utils/avatar';

const ROLE: Record<string, { n: string; d: string }> = {
  STAFF: { n: '직원', d: '공개 문서, 같은 팀의 담당자 있는 문서, 내가 담당한 문서를 볼 수 있어요.\n실명은 내가 담당한 문서만 볼 수 있어요.' },
  LEAD: { n: '팀장', d: '공개 문서와 우리 팀 문서 전부를 볼 수 있고, 그 문서들의 실명도 볼 수 있어요.\n실명을 볼 때는 사유를 남겨야 해요.' },
  AUDITOR: { n: '감사', d: '모든 문서를 볼 수 있어요.\n실명을 볼 때는 사유를 남겨야 해요.' },
};
interface RestoreRow { id: number; doc_ids: string[]; restored: number; denied: number; purpose: string | null; created_at: string }
/** 저장 전 프로필 이미지: 파일명(null 이면 이름 첫 글자) + 확대 %·위치 % */
interface AvatarDraft { avatar: string | null; zoom: number; x: number; y: number }
const PREVIEW = 96; // 미리보기 원 크기(px)
const clamp = (v: number, lo: number, hi: number) => Math.round(Math.min(hi, Math.max(lo, v)));

export default function MePage() {
  const [me, setMe] = useState<UserResponse | null>(null);
  const [log, setLog] = useState<RestoreRow[]>([]);
  const [pw, setPw] = useState({ cur: '', next: '', next2: '' });
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  // 프로필 이미지 고르기: 저장 전 초안(draft)으로 미리 보고, 확대·위치를 맞춘 뒤 저장
  const [draft, setDraft] = useState<AvatarDraft | null>(null);
  const [avatarMsg, setAvatarMsg] = useState<string | null>(null);
  const [avatarBusy, setAvatarBusy] = useState(false);
  const drag = useRef<{ px: number; py: number; x: number; y: number } | null>(null);
  const { updateUser } = useAuth();

  const syncUser = useCallback((u: UserResponse) => {
    updateUser({ avatar: u.avatar, avatarZoom: u.avatarZoom, avatarX: u.avatarX, avatarY: u.avatarY });
  }, [updateUser]);

  useEffect(() => {
    authApi.getMe().then((u) => { setMe(u); syncUser(u); }).catch((e) => setMsg({ ok: false, text: errMsg(e) }));
    apiClient.get<RestoreRow[]>('/api/me/restore-log').then((r) => setLog(r.data)).catch(() => {});
  }, [syncUser]);

  const openPicker = () => {
    if (!me) return;
    setAvatarMsg(null);
    setDraft(draft ? null : { avatar: me.avatar, zoom: me.avatarZoom ?? 100, x: me.avatarX ?? 50, y: me.avatarY ?? 50 });
  };

  const saveAvatar = async () => {
    if (!draft) return;
    setAvatarBusy(true);
    setAvatarMsg(null);
    try {
      const body = draft.avatar ? draft : { avatar: null };
      const u = (await apiClient.put<UserResponse>('/api/me/avatar', body)).data;
      setMe(u);
      syncUser(u);
      setDraft(null);
    } catch (err) {
      setAvatarMsg(errMsg(err));
    } finally {
      setAvatarBusy(false);
    }
  };

  // 미리보기를 끌어서 위치 옮기기: 오른쪽으로 끌면 사진도 오른쪽으로 (= 왼쪽 부분이 보임)
  const onDragStart = (e: PointerEvent<HTMLDivElement>) => {
    if (!draft?.avatar) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    drag.current = { px: e.clientX, py: e.clientY, x: draft.x, y: draft.y };
  };
  const onDragMove = (e: PointerEvent<HTMLDivElement>) => {
    const d = drag.current;
    if (!d || !draft) return;
    const k = 100 / PREVIEW / (draft.zoom / 100); // 화면 1px 이 위치 몇 % 인지
    setDraft({ ...draft, x: clamp(d.x - (e.clientX - d.px) * k, 0, 100), y: clamp(d.y - (e.clientY - d.py) * k, 0, 100) });
  };
  const onDragEnd = () => { drag.current = null; };

  const change = async (e: FormEvent) => {
    e.preventDefault();
    if (pw.next.length < 8) return setMsg({ ok: false, text: '새 비밀번호는 8자 이상이에요.' });
    if (pw.next !== pw.next2) return setMsg({ ok: false, text: '새 비밀번호가 서로 달라요.' });
    setBusy(true);
    try {
      await apiClient.put('/api/me/password', { currentPassword: pw.cur, newPassword: pw.next });
      setMsg({ ok: true, text: '비밀번호를 바꿨어요.' });
      setPw({ cur: '', next: '', next2: '' });
    } catch (err) {
      setMsg({ ok: false, text: errMsg(err) });
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="panel page">
      <div className="page-head"><div><h1>마이페이지</h1><p>내 정보와 권한, 비밀번호</p></div></div>
      <div className="grid2" style={{ display: 'grid', gridTemplateColumns: 'minmax(0,1fr) minmax(0,1fr)', gap: 12 }}>
        <div className="card stack">
          <div className="row">
            <button type="button" className="avatar-btn" title="프로필 이미지 바꾸기" onClick={openPicker} disabled={!me}>
              <Avatar name={me?.name ?? ''} avatar={me?.avatar} zoom={me?.avatarZoom} x={me?.avatarX} y={me?.avatarY} size={44} />
              <span className="avatar-edit-badge" aria-hidden><Pencil size={11} strokeWidth={2.5} /></span>
            </button>
            <div><h2>{me?.name}</h2><p className="small muted">{me?.email}</p></div>
          </div>
          {draft && me && (
            <div className="stack" style={{ gap: 10 }}>
              <p className="small muted">프로필 이미지를 고르고, 확대·위치를 맞춘 뒤 저장하세요.</p>
              <div className="avatar-pick">
                <button type="button" title="기본 (이름 첫 글자)" className={draft.avatar ? '' : 'on'} disabled={avatarBusy}
                  onClick={() => setDraft({ ...draft, avatar: null })}>
                  <Avatar name={me.name} size={40} />
                </button>
                {AVATARS.map((k) => (
                  <button type="button" key={k} className={draft.avatar === k ? 'on' : ''} disabled={avatarBusy}
                    onClick={() => setDraft({ avatar: k, zoom: 100, x: 50, y: 50 })}>
                    <Avatar name="" avatar={k} size={40} />
                  </button>
                ))}
              </div>
              <div className="avatar-edit">
                <div className={`avatar-preview${draft.avatar ? ' movable' : ''}`} title={draft.avatar ? '끌어서 위치 옮기기' : undefined}
                  onPointerDown={onDragStart} onPointerMove={onDragMove} onPointerUp={onDragEnd} onPointerCancel={onDragEnd}>
                  <Avatar name={me.name} avatar={draft.avatar} zoom={draft.zoom} x={draft.x} y={draft.y} size={PREVIEW} />
                </div>
                {draft.avatar && (
                  <div className="stack" style={{ gap: 6, flex: 1, minWidth: 0 }}>
                    <label className="avatar-slider"><span>확대</span>
                      <input type="range" min={100} max={300} value={draft.zoom} onChange={(e) => setDraft({ ...draft, zoom: Number(e.target.value) })} />
                      <span className="small muted">{draft.zoom}%</span></label>
                    <label className="avatar-slider"><span>좌우</span>
                      <input type="range" min={0} max={100} value={draft.x} onChange={(e) => setDraft({ ...draft, x: Number(e.target.value) })} /></label>
                    <label className="avatar-slider"><span>상하</span>
                      <input type="range" min={0} max={100} value={draft.y} onChange={(e) => setDraft({ ...draft, y: Number(e.target.value) })} /></label>
                    <p className="small muted">미리보기를 끌어서 옮길 수도 있어요.</p>
                  </div>
                )}
              </div>
              <div className="row" style={{ gap: 6 }}>
                <button type="button" className="btn btn-primary" disabled={avatarBusy} onClick={saveAvatar}>저장</button>
                {draft.avatar && (
                  <button type="button" className="btn" disabled={avatarBusy} onClick={() => setDraft({ ...draft, zoom: 100, x: 50, y: 50 })}>처음대로</button>
                )}
                <button type="button" className="btn" disabled={avatarBusy} onClick={() => setDraft(null)}>취소</button>
              </div>
              {avatarMsg && <div className="alert alert-bad small">{avatarMsg}</div>}
            </div>
          )}
          <table className="table">
            <tbody>
              <tr><td className="muted">팀</td><td>{me?.team ?? '-'}</td></tr>
              <tr><td className="muted">직급</td><td>{me?.position ?? '-'}</td></tr>
              <tr><td className="muted">역할</td><td>{me && <span className="badge badge-brand">{ROLE[me.role]?.n}</span>}{me?.admin && <span className="badge badge-gray" style={{ marginLeft: 6 }}>관리자</span>}</td></tr>
            </tbody>
          </table>
          {me && <div className="alert alert-info small" style={{ whiteSpace: 'pre-line' }}>{ROLE[me.role]?.d}</div>}
          <p className="small muted">팀·직급·역할은 관리자만 바꿀 수 있어요.</p>
        </div>
        <form className="card" onSubmit={change}>
          <h2 style={{ marginBottom: 14 }}>비밀번호 바꾸기</h2>
          <label className="field"><span>지금 비밀번호</span><input className="input" type="password" autoComplete="current-password" value={pw.cur} onChange={(e) => setPw({ ...pw, cur: e.target.value })} /></label>
          <label className="field"><span>새 비밀번호</span><input className="input" type="password" autoComplete="new-password" placeholder="8자 이상" value={pw.next} onChange={(e) => setPw({ ...pw, next: e.target.value })} /></label>
          <label className="field"><span>새 비밀번호 확인</span><input className="input" type="password" autoComplete="new-password" value={pw.next2} onChange={(e) => setPw({ ...pw, next2: e.target.value })} /></label>
          <button className="btn btn-primary" disabled={busy || !pw.cur}>바꾸기</button>
          {msg && <div className={`alert ${msg.ok ? 'alert-ok' : 'alert-bad'}`} style={{ marginTop: 10 }}>{msg.text}</div>}
        </form>
      </div>
      <div className="card" style={{ marginTop: 12 }}>
        <h2 style={{ marginBottom: 10 }}>내 실명 보기 기록</h2>
        <table className="table">
          <thead><tr><th>시각</th><th>문서</th><th>복원</th><th>권한 없어 가림</th><th>사유</th></tr></thead>
          <tbody>
            {log.map((r) => <tr key={r.id}><td className="small muted nowrap">{fmtTime(r.created_at)}</td><td className="small">{r.doc_ids.join(', ') || '-'}</td><td>{r.restored}</td><td>{r.denied}</td><td className="small">{r.purpose ?? '-'}</td></tr>)}
            {log.length === 0 && <tr><td colSpan={5} className="muted" style={{ textAlign: 'center', padding: 24 }}>아직 실명 보기를 한 적이 없어요.</td></tr>}
          </tbody>
        </table>
      </div>
    </section>
  );
}
