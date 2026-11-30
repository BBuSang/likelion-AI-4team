"""환경변수 설정. 값은 프로젝트 루트의 .env 에서 읽습니다."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]  # 최종프로젝트/AI
load_dotenv(ROOT / ".env")


def env(name, default=None):
    return os.getenv(name, default)


DB_HOST = env("DB_HOST", "localhost")
DB_PORT = int(env("DB_PORT", "5432"))
DB_NAME = env("POSTGRES_DB", "pii_rag")
RAG_DSN = f"host={DB_HOST} port={DB_PORT} dbname={DB_NAME} user=rag_user password={env('RAG_PASSWORD', '')}"
LAW_PASSWORD = env("LAW_PASSWORD", "")
NOACTION_PASSWORD = env("NOACTION_PASSWORD", "")  # 공개 RAG(비조치의견서) 읽기 전용 계정 interp_reader  # 공개 RAG(법령) 읽기 전용 계정 law_reader
VAULT_DSN = f"host={DB_HOST} port={DB_PORT} dbname={DB_NAME} user=vault_user password={env('VAULT_PASSWORD', '')}"

EMBED_PROVIDER = env("EMBED_PROVIDER", "local")  # api | hf (로컬 모델, 예: nlpai-lab/KURE-v1) | local (테스트용 해시)
EMBED_DEVICE = env("EMBED_DEVICE", "cpu")  # hf 일 때: cpu | cuda
EMBED_API_BASE = env("EMBED_API_BASE", "")
EMBED_API_KEY = env("EMBED_API_KEY", "")
EMBED_MODEL = env("EMBED_MODEL", "text-embedding-3-small")
EMBED_DIM = int(env("EMBED_DIM", "1536"))
EMBED_BATCH = int(env("EMBED_BATCH", "64"))  # 요청 1건에 넣을 문장 수 (CLOVA Studio 는 1)

LLM_API_BASE = env("LLM_API_BASE", "")
LLM_API_KEY = env("LLM_API_KEY", "")
LLM_MODEL = env("LLM_MODEL", "gpt-4o-mini")
# LLM_PROVIDER=openai 일 때 아래에서 LLM_API_* 를 덮어쓰므로 CLOVA 값은 따로 보관 (에이전트 clova 용)
CLOVA_API_BASE, CLOVA_API_KEY = LLM_API_BASE, LLM_API_KEY
RERANK = env("RERANK", "0") == "1"           # 검색 상위 결과를 LLM 으로 다시 정렬할지 (search.py)
RERANK_MODEL = env("RERANK_MODEL", "HCX-005")  # 재순위용 (빠른 모델)

# HCX-007 추론 단계. none = 끔, 빈 값 = 모델 기본(추론함, 약 5~7초 더 걸림)
LLM_REASONING_EFFORT = env("LLM_REASONING_EFFORT", "")

# LLM 제공자. clova = 위 LLM_API_BASE/KEY(.env), openai = OpenAI API.
# OpenAI 키는 OPENAI_API_KEY 또는 상위 폴더 .env 의 openai-api-key. 임베딩(bge-m3)은 제공자와 상관없이 그대로
def _openai_key():
    key = env("OPENAI_API_KEY", "")
    for f in (ROOT.parent / ".env", ROOT.parent.parent / ".env"):  # 최종프로젝트/.env, 저장소 맨 위 .env
        if key or not f.exists():
            continue
        for _line in f.read_text(encoding="utf-8").splitlines():
            if _line.strip().lower().startswith(("openai-api-key=", "openai_api_key=")):
                key = _line.split("=", 1)[1].strip().strip("\"'")
    return key


OPENAI_API_BASE = env("OPENAI_API_BASE", "https://api.openai.com/v1")
LLM_PROVIDER = env("LLM_PROVIDER", "openai")  # 2026-11-11: 모든 LLM gpt-6-luna 로 통일. clova 는 비교용
if LLM_PROVIDER == "openai":
    LLM_API_BASE = OPENAI_API_BASE
    LLM_API_KEY = _openai_key()
    LLM_MODEL = env("OPENAI_LLM_MODEL", "gpt-6-luna")
    RERANK_MODEL = env("OPENAI_RERANK_MODEL", "gpt-6-luna")
# 검색 개선 단계별 켜고 끄기 (비교 실험용, 기본은 모두 켬)
SEARCH_DOCTYPE = env("SEARCH_DOCTYPE", "1") == "1"   # 질의가 가리키는 문서 종류 가산점
STATUS_BONUS = float(env("STATUS_BONUS", "0.2"))      # 질의가 가리키는 처리 상태와 같은 문서 가산점 (0 이면 끔)
DOC_TYPE_MODE = env("DOC_TYPE_MODE", "both")  # dict = 손으로 만든 단어 사전, centroid = 종류별 평균 임베딩, both = 둘 다 (search.centroid_doc_types)
DOC_TYPE_MARGIN = float(env("DOC_TYPE_MARGIN", "0"))  # centroid: 1위 종류가 2위보다 이만큼 가까울 때만
QUERY_REGION_FILTER = env("QUERY_REGION_FILTER", "1") == "1"  # 질의에서 지역명을 이름으로 잡은 것 거르기
SELECT_FULL_MATCH = env("SELECT_FULL_MATCH", "1") == "1"  # LLM 에 조건을 다 맞춘 문서만 넘기기 (chat.py)
PERSON_DOCS = env("PERSON_DOCS", "1") == "1"  # 질문에 사람이 한 명이면 그 사람의 기록을 모두 답변 근거로 (96장)
API_GUARD = env("API_GUARD", "1") == "1"  # API 로 보내기 직전 남은 번호·이메일 모양 가리기 (pii_pipeline.guard)
ASK_BACK = env("ASK_BACK", "1") == "1"  # 동명이인을 질의 단서로 못 고르면 LLM 대신 되묻기 (chat.py)
SOFT_HOMONYM = env("SOFT_HOMONYM", "0") == "1"  # 다른 사람이라는 증거가 없는 같은 이름 확정 인물은 0.3 대신 0.7 (search._choose_person). 17장: 효과 없어 기본 끔

HMAC_KEY = env("HMAC_KEY", "")

# OpenAI 추론 모델(gpt-5·gpt-6·o 계열)은 temperature 를 못 바꾸고(1 고정) 대신 추론 강도를 받음
OPENAI_REASONING_EFFORT = env("OPENAI_REASONING_EFFORT", "none")  # none | low | medium | high | xhigh
# 답변 LLM 만 따로. none 은 답이 문서에 있는데도 "찾을 수 없습니다"가 잦음 (실패 5문항×4번: none 13/20, low 19/20,
# 답변 1.6초 → 3.5초). 2026-11-11 사용자 결정 low. 분류·계획·재순위는 위 값(none) 그대로
ANSWER_REASONING_EFFORT = env("ANSWER_REASONING_EFFORT", "low")
_REASONING_PREFIXES = ("gpt-5", "gpt-6", "o1", "o3", "o4")


def is_reasoning_model(model):
    return (model or "").startswith(_REASONING_PREFIXES)


def sampling_params(model, max_tokens=None, effort=None):
    """LLM 호출 payload 에 넣을 값. 일반 모델은 temperature 0, 추론 모델은 reasoning_effort (effort 를 주면 그 값)"""
    if is_reasoning_model(model):
        out = {"reasoning_effort": effort or OPENAI_REASONING_EFFORT}
        if max_tokens:
            out["max_completion_tokens"] = max_tokens
        return out
    out = {"temperature": 0}
    if max_tokens:
        out["max_tokens"] = max_tokens
    return out


DATA_DIR = ROOT / "data"
OUT_DIR = ROOT / "outputs"

# 상담 녹음 받아쓰기 (로컬 Whisper, CPU)
STT_MODEL = env("STT_MODEL", "medium")
STT_THREADS = int(env("STT_THREADS", "4"))
# 서버 시작 때 받아쓰기 모델을 미리 받아 읽음 (백그라운드, 처음엔 약 1.5GB 받기). 0 이면 첫 요청 때 읽음 (로컬 개발용)
STT_PRELOAD = env("STT_PRELOAD", "1") == "1"
# 모노 녹음(모노 상담·회의)에서 목소리로 사람 나누기. 문장마다 목소리 특징을 뽑아 비슷한 것끼리 묶음
STT_DIARIZE = env("STT_DIARIZE", "1") == "1"
STT_SPK_MODEL = env("STT_SPK_MODEL", "microsoft/wavlm-base-plus-sv")
STT_SPK_THRESHOLD = float(env("STT_SPK_THRESHOLD", "0.25"))   # 사람 수를 모를 때: 무리 사이 코사인 거리가 이보다 크면 다른 사람
# 받아쓰기 힌트 단어 (쉼표 구분). 회사 이름·상품·자주 쓰는 업무 말을 넣으면 소리 나는 대로 틀리게 받아쓰는 일이 줄어듦
# ('새봄은행' → '세보문행'). 실제 회사에 맞게 바꿔 씀. 빈 값이면 힌트 없음
STT_HOTWORDS = env("STT_HOTWORDS", "새봄은행,고객님,접수,재발급,분실 신고,보이스피싱,지급정지,착오송금,반환 청구,중도해지,이율,골뱅이,닷컴")

# ---------------------------------------------------------------- 최종프로젝트 추가
# 스프링 → AI 서버 호출 때 헤더 X-Service-Key 로 같이 보내는 내부 키. 빈 값이면 서버가 시작을 거부
AI_SERVICE_KEY = env("AI_SERVICE_KEY", "")

# 에이전트: 질문 분류·계획 LLM. 답변 LLM(LLM_PROVIDER)과 따로 고를 수 있게
# openai = OpenAI API (키는 위 _openai_key), clova = LLM_API_BASE/KEY(.env 의 CLOVA)
AGENT_PROVIDER = env("AGENT_PROVIDER", "openai")
AGENT_MODEL = env("AGENT_MODEL", "gpt-6-luna" if AGENT_PROVIDER == "openai" else "HCX-005")  # 2026-11-11 사용자 결정
AGENT_PLAN_MODEL = env("AGENT_PLAN_MODEL", AGENT_MODEL)  # 계획만 다른 모델로 (분류 mini + 계획 gpt-4.1 비교)
AGENT_CHAT = env("AGENT_CHAT", "1") == "1"  # /chat/ask 를 에이전트(분류 → 등록된 RAG)로. 0 이면 예전처럼 사내 RAG 바로
# 업로드 문서 자동 승인: 정답이 없는 문서는 검수 신호(pii_pipeline.detect_scored)가 없으면 사람 검수 없이 저장
AUTO_APPROVE = env("AUTO_APPROVE", "1") == "1"
