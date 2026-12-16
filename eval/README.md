# 결과물 평가(eval)

프롬프트·프로필을 바꾼 뒤 결과가 좋아졌는지 숫자로 비교한다. 설계: [docs/archive/review-2026-12/ai-output-quality.md](https://github.com/harinsd404/ptk-crm-studio/blob/main/docs/archive/review-2026-12/ai-output-quality.md) 3장.

- `inputs/*.json` — 골든 입력 8개 (`RunInput` 형식, 실제 실행 입력에서 개인 정보·업로드 사진을 빼고 만듦)
- `run_eval.py` — 골든 입력으로 ① Pod 구성 → ② 카피 (→ ③ 이미지 연출안·프롬프트) 를 앱 단계 코드로 직접 돌리고 지표를 `results/<타임스탬프>/`에 저장 (git에 올리지 않음). 서버·DB·생성 한도를 거치지 않고, 이미지는 그리지 않는다. 사람의 선택은 "경고가 가장 적은 안"으로 대신한다
- `metrics.py` — 규칙 지표. 앱의 `check_pod_plan`, `check_copy`, `unsourced_numbers`, `unsourced_claims`, `missing_conditions`, `check_brief`를 그대로 불러 센다
- `judge.py` + `judges/*.md` — ② 카피 LLM 심사 (루브릭 점수형, A/B 비교). 회사 GCP Vertex로만 돈다
- `compare.py` — 두 결과 폴더의 지표 차이를 markdown으로

## 쓰는 법

```bash
cd CRM-Studio-ai

# 1) 바꾸기 전 기준 결과 (텍스트만, 골든 8개 × 2회)
uv run python -m eval.run_eval --repeat 2 --label "기준"
# 2) 프롬프트를 고친 뒤 같은 조건으로
uv run python -m eval.run_eval --repeat 2 --label "copy.md few-shot 추가"
# 3) 비교 리포트 (PR 본문에 붙인다)
uv run python -m eval.compare eval/results/<기준 폴더> eval/results/<새 폴더> --out report.md
```

옵션

| 옵션 | 설명 |
|---|---|
| `--stage pod,copy,brief` | 어디까지 돌릴지 (기본 `pod,copy`). `brief`는 ③ 연출안·이미지 프롬프트까지 (그림은 안 그림) |
| `--inputs fold_hot_gamer,fridge_couple_cold` | 일부 입력만 |
| `--repeat N` | 입력마다 N회. 온도가 있어 1회 비교는 잡음이 크다. 2 이상이면 리포트에 반복 간 표준편차(±)가 붙고 그 안의 차이는 '잡음 범위'로 표시 |
| `--judge` | `run_eval`: 고른 카피안을 루브릭(`judges/copy_judge.md`)으로 1~5점 심사 / `compare`: 두 결과의 고른 카피안을 A/B(`judges/copy_pairwise.md`)로 비교, 순서를 바꿔 2번 묻고 둘 다 같은 쪽이어야 승 |
| `--judge-model` | 심사 모델 (기본 `gemini-3.1-pro-preview`, 환경 변수 `EVAL_JUDGE_MODEL`로도 바꿈). 생성 모델과 다르게 둔다 |

`.env`의 설정을 그대로 쓴다 (`LLM_PROVIDER=vertex`, `GOOGLE_CLOUD_PROJECT` 등, `gcloud auth application-default login`). 심사는 `LLM_PROVIDER=vertex`에서만 돌고, `mock`이면 모델을 부르지 않고 가짜 판정(전부 3점·무승부)으로 경로만 확인한다.

모델 없이 동작만 확인:

```bash
LLM_PROVIDER=mock IMAGE_PROVIDER=placeholder uv run python -m eval.run_eval --stage pod,copy,brief --judge
```

## 비용 감각 (Vertex)

골든 8개 × 1회, `pod,copy`: ① 3호출 + ② 3호출 + 안마다 과장 보정·글자 수 줄이기 0~5호출 → 입력당 약 6~20호출, 골든 8개 전체 50~160호출. `brief`를 넣으면 입력당 Pod 수만큼(5~7) 더. `--judge`는 입력당 1호출(pro 모델), `compare --judge`는 쌍마다 2호출.

## 결과 폴더

```
results/<타임스탬프>/
  meta.json        # 라벨, 커밋, 모델, 단계, 프롬프트 파일 해시(어느 프롬프트가 바뀌었는지 compare가 표시)
  metrics.json     # overall(입력별 평균의 평균), inputs(입력별), spread(반복 간 표준편차)
  runs/<입력>__r<회>.json   # 만든 안 전부 + 안별 경고·지표 + 고른 안 + 심사 결과
  pairwise_vs_<기준>.json   # compare --judge 결과
```

지표 이름과 좋은 방향은 `metrics.py`의 `METRIC_DIRECTION`. 경고 수 지표는 안 하나당 평균이다.
