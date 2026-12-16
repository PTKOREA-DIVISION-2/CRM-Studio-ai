import logging

from fastapi import APIRouter, HTTPException

from crm_ai.schemas import ProposeRequest, ProposeResponse
from crm_ai.steps.improve import note_text, propose
from crm_ai.steps.product_page import PageError, PageImportRequest, PageImportResult, import_product_page
from crm_ai.steps.profile import ProfileRequest, ProfileResult, generate_profile

logger = logging.getLogger(__name__)
router = APIRouter()


@router.post("/product-pages/import", response_model=PageImportResult, tags=["product-pages"])
async def import_page(body: PageImportRequest) -> PageImportResult:
    try:
        return await import_product_page(body)
    except PageError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:
        logger.exception("제품 페이지 가져오기 실패")
        raise HTTPException(502, str(e) or type(e).__name__) from e


@router.post("/profiles/generate", response_model=ProfileResult, tags=["profiles"])
async def make_profile(body: ProfileRequest) -> ProfileResult:
    try:
        return await generate_profile(body)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:
        logger.exception("제품 프로필 생성 실패")
        raise HTTPException(502, str(e) or type(e).__name__) from e


@router.post("/profiles/propose", response_model=ProposeResponse, tags=["profiles"])
async def propose_profile(body: ProposeRequest) -> ProposeResponse:
    try:
        draft = await propose(body.current, body.items)
    except Exception as e:
        logger.exception("프로필 개선안 생성 실패")
        raise HTTPException(502, str(e) or type(e).__name__) from e
    return ProposeResponse(draft=draft, note=note_text(draft))
