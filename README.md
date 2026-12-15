# CRM-Studio-ai

CRM AI 에셋 생성 AI 레포지토리입니다.

지금 AI 코드(프롬프트, 생성 단계, 모델 호출, 평가)는 [CRM-Studio-backend](https://github.com/PTKOREA-DIVISION-2/CRM-Studio-backend)에 있습니다.

- `app/prompts/` 단계별 프롬프트
- `app/steps/` POD·카피·이미지 등 생성 단계
- `app/providers/`, `app/llm.py` 텍스트·이미지 모델 호출
- `eval/` 카피 평가

백엔드와의 경계를 정한 뒤 이 레포로 옮깁니다.

## 커밋 전 비밀값 검사

레포가 public이라 비밀값은 올라가기 전에 막는다. 처음 한 번 설치하면 커밋할 때마다 gitleaks가 스테이징된 내용을 검사한다.

```bash
brew install gitleaks
git config core.hooksPath .githooks
```
