@README.md

## 지켜야 할 것

- AI는 회사 GCP의 Vertex AI만 쓴다. OpenAI, Gemini Developer API 같은 외부 LLM API를 제안하거나 추가하지 않는다. 인증은 ADC이고 API 키는 없다.
- 테스트는 mock 모드로만 돈다. `tests/conftest.py`가 앱을 가져오기 전에 환경 변수로 mock·임시 폴더를 강제한다. 테스트에서 실제 모델을 부르지 않는다.
- `.env`는 읽거나 커밋하지 않는다. 회사 GCP 프로젝트 ID가 들어 있다.
- 이 서버는 실행 상태를 저장하지 않는다. 요청에 온 `run`을 읽기만 하고 결과는 응답으로 돌려준다. DB에 쓰지 않는다. 파일은 공유 폴더의 `images/`와 `usage.json`에만 쓴다.
- `core/state.py`, `profile.py`, `domain.py`, `seed.py`, `feedback.py`는 백엔드와 같은 계약 모델이다. 바꾸면 백엔드 레포에도 같은 변경을 낸다.
- API 요청·응답 모양을 바꾸면 백엔드의 `app/ai.py`도 같이 바꾼다.

## 설계 원칙

- 3안은 안마다 방향(angle)을 달리해 병렬로 부른다. 한 호출에 여러 안을 쓰게 하지 않는다 (③ 연출안만 겹치지 않게 한 번에 쓴다).
- 자가 점검 대신 코드 검사. 글자 수, 헤드카피 유형, 레이아웃 연속, 스펙 근거 대조는 `steps/*.py`가 하고 `Option.warnings`로 돌려준다.
- 넘친 것만 다시 줄인다. 헤드 20자·바디 110자를 넘긴 안만 줄이기 호출을 하고, 수치·조건이 빠지면 버린다.
- 이미지에 글자를 넣지 않는다. 제품 모양은 공식 제품 사진을 참조 이미지로 함께 보내 고정한다.
- 텍스트 모델 호출은 `crm_ai/llm.py`의 `LLMClient` 하나를 거친다. 시간 제한·재시도·동시 요청 수·mock이 여기 있다.
- pydantic 모델의 docstring과 `Field(description=...)`은 모델에 보내는 JSON 스키마에 들어간다. 지우거나 바꾸면 생성 결과가 달라진다.

## 검사

파일을 고치면 `.claude/hooks/lint.py`가 그 파일에 `ruff check --fix`를 돌리고, 고치지 못한 오류는 바로 돌려준다. 변경을 마치기 전에 README의 검사 명령을 돌린다. pyright는 CI에서 `continue-on-error`라 기존 오류는 남아 있지만, 새 오류는 만들지 않는다.
프롬프트를 바꿨으면 `eval/`로 바꾸기 전후를 비교한다 (eval/README.md).

## 작업 규칙

- 작업은 GitHub 이슈로 나눈다 (`.github/ISSUE_TEMPLATE/task.md`).
- 브랜치는 `type/#이슈번호` (예: `feat/#12`, `fix/#7`).
- 커밋 메시지는 `type: 한국어로 한 일`. type은 `feat` `fix` `refactor` `perf` `docs` `test` `chore` `ci`.
- PR 본문은 `.github/pull_request_template.md`를 따르고 `close #이슈번호`를 적는다.
- 커밋할 때 `.githooks/pre-commit`(gitleaks)이 돈다. `--no-verify`로 건너뛰지 않는다. 걸리면 그 값을 지우고 다시 커밋한다.
- 코드에 주석을 남기지 않는다. 이름과 구조로 뜻이 드러나게 쓴다.
