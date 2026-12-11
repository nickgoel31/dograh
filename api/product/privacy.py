"""Privacy settings and what they do at run time.

- redact_pii: masks emails, phone numbers and card-like numbers wherever call text is shown or sent out.
- record_calls off: recordings are not offered for playback (capture itself is a platform setting, see PRODUCT_ASSUMPTIONS).
- consent_announcement: spoken first on every Live call (added when an agent goes live).
- retention_days: older recordings and transcripts are cleared by `purge_expired`.
"""

import re
from copy import deepcopy
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from api.db.models import WorkflowModel, WorkflowRunModel
from api.db.product_models import ProductSettingsModel, ProductWorkspaceModel

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_CARD = re.compile(r"\b(?:\d[ -]?){13,16}\b")
_PHONE = re.compile(r"(?<![\w])\+?\d[\d ()-]{7,}\d(?!\w)")


def redact_text(text: str | None) -> str | None:
    if not text:
        return text
    text = _EMAIL.sub("[email]", text)
    text = _CARD.sub("[card]", text)
    return _PHONE.sub("[phone]", text)


def mask_phone(phone: str | None) -> str | None:
    return None if not phone else "•••" + phone[-3:]


async def get_settings(session, workspace_id: int) -> ProductSettingsModel:
    row = await session.get(ProductSettingsModel, workspace_id)
    if row is None:
        try:  # two requests can arrive together on a new workspace; the loser reads the winner's row
            async with session.begin_nested():
                row = ProductSettingsModel(workspace_id=workspace_id, record_calls=True, redact_pii=False)
                session.add(row)
            await session.flush()
        except IntegrityError:
            row = await session.get(ProductSettingsModel, workspace_id)
    return row


async def branding_for(session, ws: ProductWorkspaceModel) -> dict:
    """Name, colour and logo for this workspace; a reseller's customers see the reseller's brand, sub-accounts inherit their agency's when they set none."""
    from api.product import resellers

    r = await resellers.reseller_of(session, ws)
    if r is not None and (r.status == "active" or r.workspace_id == ws.id):
        b = resellers.public_brand(r)
        return {"name": b["name"], "color": b["primary"], "logo": b["logo"], "accent": b["accent"], "support_email": b["support_email"], "support_phone": b["support_phone"], "powered_by": b["powered_by"], "reseller": True}
    s = await get_settings(session, ws.id)
    if not (s.brand_name or s.brand_color or s.logo_url) and ws.parent_workspace_id:
        parent = await session.get(ProductWorkspaceModel, ws.parent_workspace_id)
        if parent is not None:
            s = await get_settings(session, parent.id)
    return {"name": s.brand_name, "color": s.brand_color, "logo": s.logo_url}


async def apply_consent(session, ws: ProductWorkspaceModel, graph: dict) -> dict:
    """Prefix the announcement to the greeting of a Live graph."""
    text = (await get_settings(session, ws.id)).consent_announcement
    if not text:
        return graph
    out = deepcopy(graph)
    for n in out.get("nodes", []):
        if n.get("type") == "startCall":
            d = n.setdefault("data", {})
            g = d.get("greeting") or ""
            if not g.startswith(text):
                d["greeting"] = f"{text} {g}".strip()
                d["greeting_type"] = "text"
    return out


async def purge_expired(session, ws: ProductWorkspaceModel, now: datetime | None = None) -> int:
    """Clear recordings and transcripts older than the retention period. Returns how many calls were cleared."""
    days = (await get_settings(session, ws.id)).retention_days
    if not days:
        return 0
    cutoff = (now or datetime.now(UTC)) - timedelta(days=days)
    runs = (await session.scalars(
        select(WorkflowRunModel).join(WorkflowModel, WorkflowRunModel.workflow_id == WorkflowModel.id)
        .where(WorkflowModel.organization_id.in_([ws.live_org_id, ws.test_org_id]), WorkflowRunModel.created_at < cutoff)
    )).all()
    n = 0
    for r in runs:
        had = bool(r.recording_url) or bool((r.logs or {}).get("realtime_feedback_events"))
        if not had:
            continue
        r.recording_url = None
        r.logs = {k: v for k, v in (r.logs or {}).items() if k != "realtime_feedback_events"}
        n += 1
    await session.flush()
    return n
