from crm_ai.core.state import STEP_ORDER
from crm_ai.steps.base import Step
from crm_ai.steps.copy import CopyStep
from crm_ai.steps.image import ImageStep
from crm_ai.steps.pod import PodStep

STEPS: dict[str, Step] = {step.name: step for step in (PodStep(), CopyStep(), ImageStep())}

assert tuple(STEPS) == STEP_ORDER, "STEPS 등록 순서는 STEP_ORDER와 같아야 한다"
