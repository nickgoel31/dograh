"""Monthly rent for an Indian phone number bought through us, taken from the wallet.

The price depends on whose identity check the number is bought under: an individual covered by the platform's own, or a
customer with their own. The first month is taken when the number is bought, then every month after. For a company's
customer the company's wallet pays the platform the same amount.
"""

import calendar
import logging
import os
from datetime import UTC, datetime

from sqlalchemy import select

from api.db.models import TelephonyPhoneNumberModel
from api.db.product_models import ProductWorkspaceModel
from api.product import billing as bl
from api.product.errors import product_error
from api.product.notifications import notify

log = logging.getLogger(__name__)
OWN_KYC, SHARED_KYC = 300.0, 400.0  # rupees a month, before GST


def price(shared: bool) -> float:
    name = "PRODUCT_NUMBER_RENT_SHARED_KYC" if shared else "PRODUCT_NUMBER_RENT_OWN_KYC"
    return float(os.getenv(name) or (SHARED_KYC if shared else OWN_KYC))


def toll_free(kind: str, number: str) -> bool:
    return kind == "toll_free" or number.startswith(("+911800", "+911860"))


def rent_for(kind: str, number: str, shared: bool) -> float:
    """A toll-free number costs more: set PRODUCT_NUMBER_MONTHLY_TOLL_FREE for its price."""
    if toll_free(kind, number):
        return float(os.getenv("PRODUCT_NUMBER_MONTHLY_TOLL_FREE") or 0) or price(shared)
    return price(shared)


def next_month(d: datetime, day: int) -> datetime:
    """The same day next month, or its last day when the month is shorter."""
    y, m = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
    return d.replace(year=y, month=m, day=min(day, calendar.monthrange(y, m)[1]))


async def check_can_pay(session, ws: ProductWorkspaceModel, wallet, amount: float) -> None:
    """A number is only bought when its first month can be paid."""
    if float((await wallet.summary(ws.live_org_id)).get("balance", 0) or 0) < amount:
        raise product_error(402, "low_balance", f"This number costs ₹{amount:g} a month. Add money to your wallet first.")
    company = await bl.company_org(session, ws)
    if company is not None and not company.allow_overdraft and float(company.balance or 0.0) < amount:
        raise product_error(402, "seller_unavailable", "Numbers can't be added right now. Please contact your provider.")


async def take_due(session, wallet, row: TelephonyPhoneNumberModel, now: datetime | None = None) -> bool:
    """Charge one month if it is due. Safe to repeat: each month is charged once. The balance may go below zero, which
    pauses calls until money is added; the number is never released on its own."""
    now = now or datetime.now(UTC)
    m = row.extra_metadata or {}
    if not m.get("rent_next") or datetime.fromisoformat(m["rent_next"]) > now:
        return False
    ws = await session.scalar(select(ProductWorkspaceModel).where(ProductWorkspaceModel.live_org_id == row.organization_id))
    if ws is None:
        return False
    due = datetime.fromisoformat(m["rent_next"])
    amount, period = float(m["monthly"]), due.date().isoformat()
    await wallet.debit(ws.live_org_id, amount, f"Phone number rent: {row.address}", f"numrent:{row.id}:{period}")
    company = await bl.company_org(session, ws)
    if company is not None:
        await wallet.debit(company.id, amount, f"Customer's phone number rent: {row.address} ({ws.name})", f"numrent-w:{row.id}:{period}")
    row.extra_metadata = {**m, "rent_next": next_month(due, int(m.get("rent_day") or due.day)).isoformat()}
    if float((await wallet.summary(ws.live_org_id)).get("balance", 0) or 0) <= 0:
        await notify(session, ws.id, "billing", "Add money to keep your number working",
                     f"We took ₹{amount:g} rent for {row.address} and your wallet is empty. Calls stop until you add money.", "/billing", f"numrent:{row.id}:{period}")
    await session.commit()
    return True


async def renew_all(session, wallet) -> int:
    """Part of the scheduled job. Numbers without a rent date (given by us, brought over, or older) are left alone."""
    done = 0
    for number_id in (await session.scalars(select(TelephonyPhoneNumberModel.id))).all():  # ids: a rollback expires loaded rows
        try:
            row = await session.get(TelephonyPhoneNumberModel, number_id)
            done += bool(row) and await take_due(session, wallet, row)
        except Exception as e:  # noqa: BLE001 - one number must not stop the others
            log.error("number rent failed for number %s: %s", number_id, e)
            await session.rollback()
    return done
