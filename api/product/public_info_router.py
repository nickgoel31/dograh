"""Public pages that need no sign-in: platform status, changelog, API reference and the SDK files."""

from pathlib import Path

from fastapi import APIRouter, Depends, Query
from fastapi.responses import PlainTextResponse
from sqlalchemy import select

from api.db.product_models import ProductResellerModel
from api.product import api_reference, status_page
from api.product.changelog import CHANGELOG
from api.product import resellers as rs
from api.product.deps import get_session
from api.product.errors import product_error

router = APIRouter(prefix="/product/public", tags=["public-info"])
SDK_DIR = Path(__file__).parent / "sdk"
SDK_FILES = {"python": "swarvo.py", "typescript": "swarvo.ts"}


@router.get("/status")
async def status(session=Depends(get_session)):
    return await status_page.summary(session)


@router.get("/changelog")
async def changelog():
    return [{"date": e["date"], "title": e["title"], "items": [{"kind": k, "text": t} for k, t in e["items"]]} for e in CHANGELOG]


@router.get("/api-reference")
async def reference():
    return api_reference.reference("{base}")


@router.get("/sdk/{lang}", response_class=PlainTextResponse)
async def sdk(lang: str):
    name = SDK_FILES.get(lang)
    if name is None:
        raise product_error(404, "not_found", "There is no client for that language yet.")
    return PlainTextResponse((SDK_DIR / name).read_text(encoding="utf-8"), headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/domain-check")
async def domain_check(domain: str = Query(max_length=253), session=Depends(get_session)):
    """For the web server: may it get an HTTPS certificate for this address? Only for a company domain the platform owner has switched on,
    so nobody can make the server request certificates for addresses that are not ours to serve."""
    r = await session.scalar(select(ProductResellerModel).where(ProductResellerModel.custom_domain == rs.host_of(domain), ProductResellerModel.domain_ok.is_(True)))
    if r is None:
        raise product_error(404, "unknown_domain", "Not a company domain.")
    return {"ok": True}
