# CRM-Studio-ai

CRM 시안의 AI 생성을 맡는 내부 서버다. 단계별 3안 생성(① Pod 순서·레이아웃, ② 카피, ③ 이미지), 수정 요청, 규칙 검사, 삼성닷컴 페이지 정리, 제품 규칙 만들기·개선안을 한다.
[CRM-Studio-backend](https://github.com/PTKOREA-DIVISION-2/CRM-Studio-backend)만 이 서버를 부른다. 화면과 사용자는 이 서버를 직접 보지 않는다.

## 스택

FastAPI · uv · LangChain · google-genai. 모델은 회사 GCP의 Vertex AI Gemini만 쓴다 (텍스트 `gemini-3.5-flash`, 이미지 `gemini-3.1-flash-image`). 외부 LLM API는 회사 정책상 쓸 수 없다.

## 백엔드와 나눠 쓰는 것

두 서버는 같은 머신에서 같은 폴더를 본다.

| 폴더 | AI 서버가 하는 일 |
|---|---|
| `DATA_DIR` (`data/runs`) | 실행의 제품 사진(`{id}/product`)을 읽고, 만든 이미지를 `{id}/images`에 쓴다 |
| `UPLOAD_DIR` (`data/uploads`) | 제품 규칙을 만들 때 올린 사진을 읽는다 |
| `PRODUCT_IMAGE_DIR` (`assets/product`) | 예전 실행의 기본 제품 사진, `style_anchor` |
| `data/usage.json` | Vertex 이미지 호출 수를 기록한다. 백엔드는 생성 전에 읽어 하루 한도를 확인한다 |
| `DB_PATH` (`data/app.db`) | `scripts/save_pool.py`만 읽기 전용으로 연다 |

비워 두면 옆에 클론한 `../CRM-Studio-backend` 아래를 쓴다. 서버에서는 `.env`에 실제 경로를 적는다.

## 실행

```bash
cp .env.example .env                                  # 처음 한 번. LLM_PROVIDER=mock, IMAGE_PROVIDER=placeholder
uv run uvicorn crm_ai.main:app --port 8100 --reload   # http://127.0.0.1:8100/docs
curl http://127.0.0.1:8100/health
```

백엔드보다 먼저 켠다. `127.0.0.1`에만 열고 밖에 열지 않는다 (인증이 없다).

실제 생성은 `gcloud auth application-default login`(Vertex AI 권한이 있는 회사 계정) 뒤 `.env`를 `LLM_PROVIDER=vertex`, `IMAGE_PROVIDER=vertex`, `GOOGLE_CLOUD_PROJECT=<프로젝트 ID>`로 바꾸고 다시 켠다.

## API

| 요청 | 하는 일 |
|---|---|
| `POST /steps/{pod,copy}/generate` | ①② 3안. 본문 `{run, slots, feedback}`, 응답 `{slots: {슬롯: SlotState}}` |
| `POST /steps/image/generate` | ③ 이미지. NDJSON 스트림으로 안이 끝날 때마다 `{"type":"option"}`·`{"type":"failure"}`, 마지막에 `done` 또는 `error` |
| `POST /steps/copy/revise`, `/steps/image/revise` | Pod 카피·이미지 한 장 수정 요청 → `Option` |
| `POST /steps/{step}/options` | 사람이 고친 안(`edited: true`)이나 순서가 바뀐 안을 검사해 경고를 붙인 `Option` 목록. 형식이 틀리면 422 |
| `POST /product-pages/import` | 삼성닷컴 제품 페이지를 읽어 입력 데이터로 정리 |
| `POST /profiles/generate`, `/profiles/propose` | 사진으로 제품 규칙 만들기, 피드백으로 개선안 |
| `GET /health` | provider·모델·오늘 이미지 수 |

모델이 끝내 실패하면 502이고 `detail`에 이유가 있다. 스키마는 `/docs`에서 본다.

## 설정 (`.env`)

| 이름 | 기본값 | 설명 |
|---|---|---|
| `LLM_PROVIDER` | `mock` | `mock` / `vertex` / `openai`(Ollama·vLLM) |
| `IMAGE_PROVIDER` | `placeholder` | `placeholder` / `pool`(`assets/image_pool`) / `vertex` |
| `GOOGLE_CLOUD_PROJECT` | | vertex일 때 필수 |
| `GOOGLE_CLOUD_LOCATION` | `global` | |
| `VERTEX_TEXT_MODEL` | `gemini-3.5-flash` | |
| `VERTEX_THINKING_LEVEL` | `low` | `low`/`medium`/`high`. 높일수록 느리다 |
| `VERTEX_IMAGE_MODEL` | `gemini-3.1-flash-image` | |
| `VERTEX_IMAGE_FALLBACK_MODEL` | `gemini-2.5-flash-image` | 위 모델이 계속 429면 대신 쓴다 |
| `IMAGE_FALLBACK_MINUTES` | `10` | 대체 모델로 넘어간 뒤 위 모델을 건너뛰는 시간 |
| `IMAGE_CONCURRENCY` | `1` | 동시 이미지 요청 수 |
| `NUM_OPTIONS` | `3` | 단계마다 만드는 안 개수 |
| `IMAGE_DAILY_LIMIT` | `100` | 백엔드와 같게 둔다. 사용량 파일이 깨졌을 때 한도를 다 쓴 것으로 기록하는 데 쓴다 |
| `LLM_BASE_URL`, `LLM_MODEL` | `http://localhost:11434/v1`, `qwen3:8b` | `LLM_PROVIDER=openai`일 때만 |
| `DATA_DIR`, `UPLOAD_DIR`, `PRODUCT_IMAGE_DIR`, `DB_PATH` | `../CRM-Studio-backend/...` | 위 "백엔드와 나눠 쓰는 것" |

## 폴더

```
crm_ai/
  main.py config.py llm.py   앱, 설정, LLMClient(텍스트 모델 호출을 한곳에서)
  schemas.py                 API 요청·응답
  api/        steps · pages
  steps/      base(3안 병렬 + 검사) · pod · copy · image · product_page · profile · improve
  providers/  이미지: placeholder / pool / vertex
  prompts/    단계별 프롬프트, original/(원본 P1·P2·P3)
  core/       state · profile · domain · seed · feedback (백엔드와 같은 계약 모델), files(공유 폴더 경로), usage, prompts
eval/         골든 입력·지표·LLM 심사·비교 (eval/README.md)
scripts/      save_pool (실행의 이미지를 assets/image_pool에 저장)
tests/        pytest
```

`core/state.py`, `profile.py`, `domain.py`, `seed.py`는 백엔드에도 같은 내용으로 있다. 바꾸면 두 레포를 같이 바꾼다. 백엔드 테스트가 두 쪽 스키마가 같은지 확인한다.

## 프롬프트

| 파일 | 단계 |
|---|---|
| `crm_ai/prompts/pod.md` | ① Pod 순서·레이아웃 |
| `crm_ai/prompts/copy.md`, `copy_*.md` | ② 카피, 과장 보정·줄이기·수정 요청 |
| `crm_ai/prompts/image_brief.md` | ③ Pod별 이미지 연출안 |
| `crm_ai/prompts/image_model.md` | ③ 이미지 모델 프롬프트 (P2) |
| `crm_ai/prompts/product_page.md` | 삼성닷컴 페이지 → 입력 데이터 |
| `crm_ai/prompts/profile.md`, `improve.md` | 제품 규칙 만들기, 피드백 개선안 |

`## system` / `## human` 아래가 각각 시스템·사용자 메시지, `{input_data}` 같은 중괄호는 변수다. 중괄호 글자는 `{{ }}`로 쓴다.
`.md` 프롬프트는 처음 읽은 뒤 메모리에 두므로 고친 뒤 서버를 다시 켠다. `image_model.md`는 매번 다시 읽는다. ④ HTML 템플릿은 백엔드에 있다.

## 검사

```bash
uv run ruff check .
uv run pytest
uv run pyright
```

CI(`.github/workflows/ci.yml`)가 같은 순서로 돈다. pyright는 남은 타입 오류 때문에 아직 실패해도 막지 않는다.
API나 계약 모델을 바꿨으면 백엔드에서 `uv lock --upgrade-package crm-ai` 후 백엔드 테스트도 돌린다.

## 커밋 전 비밀값 검사

레포가 public이라 비밀값은 올라가기 전에 막는다. 처음 한 번 설치하면 커밋할 때마다 gitleaks가 스테이징된 내용을 검사한다.

```bash
brew install gitleaks
git config core.hooksPath .githooks
```
