// 가린 글 + "실명 보기" 버튼. 실명은 이 컴포넌트 상태에만 두고 저장하지 않음 (다시 가리면 버림)
import { useState } from 'react';
import { AlertTriangle, Eye, EyeOff } from 'lucide-react';
import { useAuth } from '@/shared/contexts/AuthContext';
import { errMsg } from '@/shared/utils/error';
import { applyReveal } from '@/shared/utils/pii';
import * as chatApi from '../api/chat.api';
import type { RestoreResult } from '../api/chat.api';
import AnswerMarkdown from './AnswerMarkdown';
import MaskedText from './MaskedText';
import RestoreModal from './RestoreModal';

interface Props {
  text: string;
  docIds: string[];
  onCite?: (docId: string) => void;
  compact?: boolean;
  markdown?: boolean; // 답변: 마크다운으로 꾸며 보여 줌 (문서 조각은 원문 그대로)
  labels?: boolean; // 근거 문서: 소제목(질의요지:·회답: …) 굵게
  reveal?: Record<string, string>; // 질문에 쓴 이름 중 데이터에 없는 사람: {토큰: 친 말} — 가리지 않고 보여 줌 (화면에서만)
  allowHtmlTable?: boolean; // 금융상품 근거: 서버가 검증한 HTML 표
}

export default function Restorable({ text, docIds, onCite, compact, markdown, labels, reveal, allowHtmlTable }: Props) {
  const { user } = useAuth();
  const [result, setResult] = useState<RestoreResult | null>(null);
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  // 예전 대화: 근거 문서가 다시 적재·삭제돼 지금 DB 에 없으면 되돌릴 값이 없음 (권한·시간 때문이 아님)
  const docsGone = !!result && result.restored === 0 && !result.denied.length && !result.outside?.length && !result.docs.length
    && docIds.some((d) => /^(?![LOF])[A-Z]\d/.test(d)); // 사내 문서만 (L·O·F 번호는 회신 사례)s
  const shown = applyReveal(result ? result.text : text, reveal); // 서버로는 토큰 상태 그대로 보냄
  const hasToken = /<[A-Z_]+_[0-9A-Za-z]+>/.test(applyReveal(text, reveal));

  const run = async (purpose?: string) => {
    setAsking(false);
    setBusy(true);
    setError('');
    try {
      setResult(await chatApi.restore(text, docIds, purpose));
    } catch (e) {
      setError(errMsg(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      {markdown ? (
        <AnswerMarkdown text={shown} onCite={onCite} denied={result?.denied} allowHtmlTable={allowHtmlTable} />
      ) : (
        <div style={{ whiteSpace: 'pre-wrap', fontSize: compact ? 12 : 14, lineHeight: 1.8 }}>
          <MaskedText text={shown} onCite={onCite} denied={result?.denied} labels={labels} />
        </div>
      )}
      {hasToken && (
        <div className="row" style={{ marginTop: 8, justifyContent: 'flex-end', gap: 8 }}>
          {result && (
            <span className="small muted">
              {result.restored}개 복원{result.denied.length ? ` · ${result.denied.length}개는 권한이 없어 가린 채로` : ''}
              {result.outside?.length ? ` · ${result.outside.length}개는 근거 문서 밖이라 가린 채로` : ''}
              {docsGone ? ' · 근거 문서가 다시 적재되거나 삭제되어 되돌릴 값이 없어요. 새로 질문해 주세요' : result.unknown?.length ? ` · ${result.unknown.length}개는 답변 검사에서 가린 말이라 되돌릴 값이 없어요` : ''}
            </span>
          )}
          {result ? (
            <button className="btn btn-sm" onClick={() => setResult(null)}><EyeOff size={14} aria-hidden /> 다시 가리기</button>
          ) : (
            <button className="btn btn-sm btn-outline" disabled={busy}
                    onClick={() => (user?.role === 'AUDITOR' || user?.role === 'LEAD' ? setAsking(true) : run())}>
              <Eye size={14} aria-hidden /> {busy ? '확인 중…' : '실명 보기'}
            </button>
          )}
        </div>
      )}
      {!!result?.warnings?.length && (
        <div className="access-warn" role="alert">
          <p><AlertTriangle size={14} aria-hidden /> <b>이 실명 보기는 이상 접근 기준에 걸렸어요.</b> 관리자 화면에 기록되어 표시됩니다.</p>
          <ul>{result.warnings.map((w) => <li key={w.rule}>{w.ruleKo}: {w.detail}</li>)}</ul>
          <p className="small">업무상 필요한 조회라면 사유를 구체적으로 남겨 주세요.</p>
        </div>
      )}
      {error && <div className="alert alert-bad" style={{ marginTop: 8 }}>{error}</div>}
      {asking && <RestoreModal onCancel={() => setAsking(false)} onConfirm={run} />}
    </div>
  );
}
