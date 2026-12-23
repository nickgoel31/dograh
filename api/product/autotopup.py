"""Low balance, auto top-up: we email the owner a one-tap payment link for their chosen amount (once each time it runs low, not every day).
Money is never taken without the customer paying, so this works with any card or UPI."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from api.db.models import UserModel
from api.db.product_models import ProductBillingSettingsModel, ProductPaymentModel, ProductResellerModel, ProductWorkspaceModel
from api.product import config, emailer
from api.product.payments import PaymentError, get_payments
from api.product.privacy import get_settings


async def send_links(session, wallet, mailer: emailer.Mailer, provider=None, now: datetime | None = None) -> int:
    now = now or datetime.now(UTC)
    prov = provider or get_payments()
    platform_ok = prov is not None and hasattr(prov, "create_link")
    sent = 0
    for b in (await session.scalars(select(ProductBillingSettingsModel).where(ProductBillingSettingsModel.auto_topup_enabled.is_(True)))).all():
        if not (b.auto_topup_threshold and b.auto_topup_amount):
            continue
        ws = await session.get(ProductWorkspaceModel, b.workspace_id)
        if ws is None or ws.adopted:
            continue
        st = await get_settings(session, ws.id)
        if float((await wallet.summary(ws.live_org_id)).get("balance") or 0) >= b.auto_topup_threshold:
            st.topup_link_at = None  # topped up: the next time it runs low, one new link is sent
            continue
        if st.topup_link_at:  # already sent for this low spell: no daily repeats
            continue
        owner = await session.get(UserModel, ws.owner_user_id)
        if owner is None or not owner.email:
            continue
        if ws.reseller_workspace_id:  # a reseller's customer pays the reseller's own gateway, never the platform's
            from api.product import reseller_pay, resellers

            r = await session.get(ProductResellerModel, ws.reseller_workspace_id)
            if r is None or not r.domain_ok or not r.custom_domain or await reseller_pay.active_gateway(session, r.workspace_id) is None:
                continue
            base = f"https://{resellers.address_of(r)}"
            try:
                out = await reseller_pay.begin(session, ws, {"email": owner.email, "id": str(owner.id)}, b.auto_topup_amount, base)
            except PaymentError:
                continue
            url = out["redirect_url"] or f"{base}/billing"  # gateways that need a form post cannot be emailed as a link: open Billing instead
        else:
            if not platform_ok:
                continue
            from api.product import billing as bl

            tax, total = await bl.with_gst(session, ws, b.auto_topup_amount)
            try:
                link_id, url = await prov.create_link(total, config.CURRENCY, f"auto-{ws.id}-{int(now.timestamp())}", owner.email, f"Add money to your {config.PRODUCT_NAME} balance")
            except PaymentError:
                continue
            session.add(ProductPaymentModel(workspace_id=ws.id, provider=prov.name, order_id=link_id, amount=b.auto_topup_amount, tax=tax, currency=config.CURRENCY, kind="link"))
        st.topup_link_at = now
        await mailer.send(owner.email, "Your balance is running low", f"Your balance is low. Add {config.CURRENCY} {b.auto_topup_amount:,.0f} in one tap: {url}",
                          emailer.wrap("Your balance is running low", f"<p>Your balance for <b>{ws.name}</b> is below your reminder level. Add <b>{config.CURRENCY} {b.auto_topup_amount:,.0f}</b> in one tap, so your agents keep answering.</p>", ("Add money", url)))
        sent += 1
    await session.commit()
    return sent
