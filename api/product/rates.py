"""The workspace's current price per minute, from how much money its wallet holds."""

from sqlalchemy import select

from api.db.models import OrganizationModel
from api.db.models import WalletLedgerModel
from api.db.product_models import ProductBillingSettingsModel, ProductPracticeChargeModel, ProductWorkspaceModel
from api.product import billing as bl
from api.product import pricing


async def month_minutes(session, ws: ProductWorkspaceModel) -> float:
    start, end = bl.month_bounds(bl.current_period())
    return sum(e["minutes"] for e in await bl.usage_entries(session, ws.live_org_id, start, end))


async def rate_override(session, ws: ProductWorkspaceModel) -> float | None:
    """A price per minute the platform owner set by hand for the account that pays for this workspace (the main account, for a sub-account on a shared wallet)."""
    payer = ws
    if ws.billing_mode == "shared" and ws.parent_workspace_id:
        payer = await session.get(ProductWorkspaceModel, ws.parent_workspace_id) or ws
    s = await session.get(ProductBillingSettingsModel, payer.id)
    return float(s.voice_rate) if s is not None and s.voice_rate is not None and s.voice_rate >= 0 else None


async def company_slabs(session, ws: ProductWorkspaceModel, kind: str):
    """(price steps, the paying workspace) when this workspace is a customer of a company that set price steps for AI voice ('voice') or IVR ('ivr'), else (None, payer)."""
    from api.db.product_models import ProductResellerModel

    payer = ws
    if ws.billing_mode == "shared" and ws.parent_workspace_id:
        payer = await session.get(ProductWorkspaceModel, ws.parent_workspace_id) or ws
    if payer.reseller_workspace_id is None:
        return None, payer
    r = await session.get(ProductResellerModel, payer.reseller_workspace_id)
    steps = (r.voice_slabs if kind == "voice" else r.ivr_slabs) if r is not None else None
    return (steps or None), payer


async def company_pulse(session, ws: ProductWorkspaceModel, kind: str) -> int | None:
    """The billing cycle a company set for its customers (30 or 60 seconds), or None when it set none or this isn't a company's customer."""
    from api.db.product_models import ProductResellerModel

    payer = ws
    if ws.billing_mode == "shared" and ws.parent_workspace_id:
        payer = await session.get(ProductWorkspaceModel, ws.parent_workspace_id) or ws
    if payer.reseller_workspace_id is None:
        return None
    r = await session.get(ProductResellerModel, payer.reseller_workspace_id)
    if r is None:
        return None
    return r.voice_pulse if kind == "voice" else r.ivr_pulse


async def workspace_rate(session, ws: ProductWorkspaceModel) -> float:
    """Today's price: the owner's hand-set price if there is one, else the cheapest slab the wallet has ever filled. A slab, once reached, is kept as the balance goes down."""
    fixed = await rate_override(session, ws)
    if fixed is not None:
        return fixed
    steps, payer = await company_slabs(session, ws, "voice")
    if steps:
        from api.product.resellers import slab_rate

        payer_org = await session.get(OrganizationModel, payer.live_org_id)
        now = slab_rate(steps, float(payer_org.balance or 0.0) if payer_org is not None else 0.0, await company_pulse(session, ws, "voice") or 60)
        ps = await session.get(ProductBillingSettingsModel, payer.id)
        return min(now, ps.locked_rate) if ps is not None and ps.locked_rate else now
    org = await session.get(OrganizationModel, ws.live_org_id)
    now = pricing.rate_for_balance(float(org.balance or 0.0) if org is not None else 0.0)
    s = await session.get(ProductBillingSettingsModel, ws.id)
    return min(now, s.locked_rate) if s is not None and s.locked_rate else now


async def run_rates(session, ws: ProductWorkspaceModel, limit: int = 50000) -> dict[int, float]:
    """The price per minute each call was actually charged at, so old calls keep the price they had."""
    out: dict[int, float] = {}
    rows = await session.execute(select(WalletLedgerModel.workflow_run_id, WalletLedgerModel.rate_snapshot).where(
        WalletLedgerModel.organization_id == ws.live_org_id, WalletLedgerModel.entry_type == "usage",
        WalletLedgerModel.workflow_run_id.is_not(None), WalletLedgerModel.rate_snapshot.is_not(None)).order_by(WalletLedgerModel.id.desc()).limit(limit))
    for run_id, rate in rows.all():
        out[run_id] = float(rate)
    prac = await session.execute(select(ProductPracticeChargeModel.run_id, ProductPracticeChargeModel.minutes, ProductPracticeChargeModel.amount).where(
        ProductPracticeChargeModel.workspace_id == ws.id, ProductPracticeChargeModel.minutes > 0))
    for run_id, minutes, amount in prac.all():
        out[run_id] = round(float(amount) / float(minutes), 4)
    return out


async def sync_org_rate(session, ws: ProductWorkspaceModel) -> float:
    """Point the Live wallet's rate at the slab its balance is in (brought-over organizations keep their own rate)."""
    rate = await workspace_rate(session, ws)
    org = await session.get(OrganizationModel, ws.live_org_id)
    if ws.billing_mode == "shared":
        return rate  # the parent's price and cycle apply
    cycle = await company_pulse(session, ws, "voice")
    if cycle and org is not None:
        org.billing_pulse = cycle
    if await rate_override(session, ws) is not None:
        if org is not None:
            org.billing_rate = rate  # a price the owner set by hand: used as it is, also for brought-over organizations
        return rate
    steps, _ = await company_slabs(session, ws, "voice")
    if steps:
        s = await session.get(ProductBillingSettingsModel, ws.id)
        if s is not None and (not s.locked_rate or rate < s.locked_rate):
            s.locked_rate = rate  # the cheapest step reached stays until the company changes its prices
        if org is not None:
            org.billing_rate = rate
        return rate
    if org is not None and org.wallet_enabled and not ws.adopted:
        s = await session.get(ProductBillingSettingsModel, ws.id)
        if s is not None and (not s.locked_rate or rate < s.locked_rate):
            s.locked_rate = rate  # remember the cheapest slab reached
        org.billing_rate = rate
        org.billing_pulse = 30 if s is not None and s.voice_pulse == 30 else 60  # per minute, rounded up, unless the owner chose every 30 seconds
    return rate


async def sync_all(session) -> int:
    n = 0
    for ws in (await session.scalars(select(ProductWorkspaceModel).where(ProductWorkspaceModel.adopted.is_(False) | ProductWorkspaceModel.id.in_(select(ProductBillingSettingsModel.workspace_id).where(ProductBillingSettingsModel.voice_rate.is_not(None)))))).all():
        await sync_org_rate(session, ws)
        n += 1
    await session.commit()
    return n
