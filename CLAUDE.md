@README.md

## 지금 상태

이 레포에는 아직 코드가 없다. AI 코드는 CRM-Studio-backend의 `app/prompts/`, `app/steps/`, `app/providers/`, `app/llm.py`, `eval/`에 있다. AI 작업은 백엔드 레포에서 하고, 옮기는 일은 경계를 정한 이슈로 진행한다.

옮길 때 정할 것:

- 백엔드가 이 코드를 Python 패키지로 설치할지, 별도 서버로 HTTP 호출할지
- `app.core.state`, `app.core.profile`, `app.core.db` 의존을 어떻게 끊을지
- 테스트를 mock 모드로만 돌리는 규칙(백엔드 `tests/conftest.py`)을 함께 가져오기
- 코드가 들어오면 `.github/workflows/ci.yml`에 ruff·pytest를 추가하기

## 지켜야 할 것

- AI는 회사 GCP의 Vertex AI만 쓴다. OpenAI, Gemini Developer API 같은 외부 LLM API를 제안하거나 추가하지 않는다. 인증은 ADC이고 API 키는 없다.
- `.env`는 읽거나 커밋하지 않는다.

## 작업 규칙

- 작업은 GitHub 이슈로 나눈다 (`.github/ISSUE_TEMPLATE/task.md`).
- 브랜치는 `type/#이슈번호` (예: `feat/#12`, `fix/#7`).
- 커밋 메시지는 `type: 한국어로 한 일`. type은 `feat` `fix` `refactor` `perf` `docs` `test` `chore` `ci`.
- PR 본문은 `.github/pull_request_template.md`를 따르고 `close #이슈번호`를 적는다.
- 커밋할 때 `.githooks/pre-commit`(gitleaks)이 돈다. `--no-verify`로 건너뛰지 않는다. 걸리면 그 값을 지우고 다시 커밋한다.
- 코드에 주석을 남기지 않는다. 이름과 구조로 뜻이 드러나게 쓴다.
