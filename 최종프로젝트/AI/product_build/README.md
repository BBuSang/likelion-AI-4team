# 금융상품 RAG 데이터 만들기 `AI/product_build/`

신한은행 상품공시 PDF 247개에서 금융상품 RAG(`AI/app/rag_public/product/`)가 읽는 청크·공통 조항·용어집·문서 연결표를 만드는 코드입니다.
서버는 이 코드를 부르지 않고, 여기서 만든 결과 파일만 읽습니다.

- 원본 PDF와 중간 결과(추출 글·섹션·LLM 저장 결과·화면용 표)는 은행 문서 원문이라 저장소에 올리지 않습니다 (`data/`, git 제외). 담당자에게 받아 `AI/product_build/data/` 에 둡니다
- 코드는 담당자 작업 폴더의 `analysis/`·`models/` 와 같은 파일입니다. 경로는 스크립트 폴더의 한 단계 위(`AI/product_build/`)를 기준으로 잡습니다
- LLM 을 쓴 단계(표 재추출·그림 속 글자·띄어쓰기 보완)는 저장한 결과를 다시 쓰므로, 같은 데이터로 다시 만들 때는 API 를 부르지 않습니다

## 처리 순서

| 단계 | 파일 | 내용 |
|---|---|---|
| 수집 정리 | `build_doc_map`, `build_discontinued`, `build_rate_notice` | 상품 391 · 문서 247 연결표, 판매 중지 목록, 고시 금리 |
| 글 뽑기 | `extract_pdf`, `ocr_pdf` | PyMuPDF 로 쪽 글, 이미지뿐인 PDF 1개는 macOS Vision OCR |
| 표·글 다듬기 | `s59_text_build` | 아래 고침을 정한 순서로 한 번에 적용 (`data/text` → `data/text_v2`) |
| 반복 문구·쪽 역할 | `survey_formats`, `s2_strip_headers`, `s3_page_roles`, `s4_meta` | 머리말·꼬리말, 사본·요약 쪽 분리, 기준일·시행일 |
| 섹션 | `s5_row_labels`, `s5_split`, `s6_linebreaks`, `s7_common` | 표형·조문형 섹션 나누기, 줄 잇기, 여러 문서에 같은 공통 조항 |
| 정형 추출 | `s8_extract` | 금리·수수료·우대조건 (LLM, 결과 저장) |
| 청크 | `s9_load_db`, `s10_chunks` | 청크·공통 조항·용어집, 검색용 글(`embed_text`)·본문(`content`)·근거 화면 글(`display`) |

`s59_text_build` 가 적용하는 고침 (모두 원문 글자 대조를 통과한 것만 반영)

| 순서 | 파일 | 고침 |
|---|---|---|
| 1 | `s40_table_extract`, `s44_table_extract2` | 칸마다 한 줄로 풀린 표·도식을 쪽 이미지 + 원문 글자로 md 표로 (1차·2차) |
| 2 | `s48_image_text` | 글자 층에 없고 그림에만 있던 글자 넣기 |
| 3 | `s49_space_gap` | 공백 문자 없이 글자 간격으로 띄어 쓴 문서의 띄어쓰기 되살리기, 장평 줄인 글꼴 |
| 4 | `s53_table_manual` | 규칙으로 안 되는 표 깨짐 2곳 (글자는 옮기기만) |
| 5 | `s55_pdf_tables` | 줄글로 풀린 작은 표를 PDF 칸 좌표로 md 표로 |
| 6 | `s58_ocr_review` | OCR 문서를 쪽 그림과 대조해 바로잡은 글 |

근거 화면 글: `s54_md_html`(md 표 → HTML 표, 병합 칸), `s56_display`(설명서 '구분 | 내용' 틀 2칸 표, PDF 줄바꿈 잇기). 검색용 글은 바꾸지 않아 검색 결과는 그대로입니다.

## 다시 만들기

```bash
cd AI/product_build
python analysis/build_doc_map.py && python analysis/extract_pdf.py
python analysis/s59_text_build.py apply
python analysis/survey_formats.py && python analysis/s2_strip_headers.py && python analysis/s3_page_roles.py && python analysis/s4_meta.py
python analysis/s5_split.py && python analysis/s6_linebreaks.py && python analysis/s7_common.py
python analysis/s8_extract.py run-all
python analysis/s9_load_db.py && python analysis/s10_chunks.py build
```

`s9_load_db`·`s10_chunks` 의 일부 명령은 담당자 확인용 DB(`DATABASE_URL`)를 씁니다. `s10_chunks.py build` 의 결과만 서버에 필요합니다.

## 서버에 반영하기

1. `data/chunks/chunks.jsonl`·`clauses.jsonl`·`glossary.jsonl` → `AI/data/public_rag/product/chunks/` (git 제외)
2. `data/meta/` 의 `products`·`documents`·`product_docs`·`document_clause`·`discontinued` csv → `AI/data/public_rag/product/meta/`
3. `python AI/scripts/build_product_vectors.py` 로 벡터를 다시 만듭니다 (바뀐 글만 계산)

`document_clause.csv` 의 공통 조항 번호는 같은 때 만든 `clauses.jsonl` 과 짝이라, 둘을 함께 바꿉니다.
재순위 LLM 점수(`AI/outputs/public_rag/product/rerank_score.jsonl`)는 후보 글 해시가 키에 들어 있어 새 청크에서는 저절로 다시 계산합니다. 상품명 고르기 결과는 상품 이름 기준이라 그대로 씁니다.

현재 결과: 청크 2,212 · 공통 조항 192 · 용어 29 (청크 모두 근거 화면 글 있음).

## 필요한 패키지

`pymupdf`, `kiwipiepy`, `openai`, `python-dotenv`, `pydantic`, `psycopg`, `openpyxl`, `sentence-transformers`. OCR(`ocr_pdf`)은 macOS 에서 `pyobjc-framework-Vision`.
