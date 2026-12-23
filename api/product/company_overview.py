"""What a company's own page shows: what it pays, what it charges, what its customers used and what it kept."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.db.models import OrganizationModel, WalletLedgerModel
from api.db.product_models import (
    ProductIvrCallModel,
    ProductPayClaimModel,
    ProductPaymentModel,
    ProductPracticeChargeModel,
    ProductResellerModel,
    ProductWorkspaceModel,
)
from api.product import billing as bl
from api.product import config
from api.product import ivr as ivr_mod
from api.product.resellers import customers, ivr_wholesale_rate, wholesale_rate
from api.services.billing.wallet_service import step_price, wholesale_price

PRODUCTS = ("voice", "ivr")


async def _own_org(session: AsyncSession, r: ProductResellerModel) -> OrganizationModel:
    ws = await session.get(ProductWorkspaceModel, r.workspace_id)
    return await session.get(OrganizationModel, ws.live_org_id, populate_existing=True)


async def sales(session: AsyncSession, subs: list[ProductWorkspaceModel], start: datetime, end: datetime) -> list[dict]:
    """Everything the company's customers used (calls, practice calls and IVR) and what it was worth at the company's price."""
    out = []
    for w in subs:
        for e in await bl.usage_entries(session, w.live_org_id, start, end) + await bl.practice_entries(session, w, start, end):
            out.append({"at": e["at"], "org": w.live_org_id, "product": "ivr" if e.get("ivr") else "voice", "minutes": e["minutes"], "revenue": e["value"]})
    return out


async def costs(session: AsyncSession, own_org_id: int, start: datetime, end: datetime) -> list[dict]:
    """What the company's wallet really paid us for its customers. The price can change with its steps, so this reads the wallet's own history."""
    rows = (await session.scalars(select(WalletLedgerModel).where(
        WalletLedgerModel.organization_id == own_org_id, WalletLedgerModel.created_at >= start, WalletLedgerModel.created_at < end))).all()
    out, ivr, practice = [], {}, {}
    for row in rows:
        key = row.idempotency_key or ""
        spent = -float(row.money_delta or 0.0)
        if row.entry_type == "wholesale":
            if not (row.details or {}).get("refunded"):
                out.append({"at": row.created_at, "org": row.source_org_id, "product": "voice", "cost": spent})
        elif key.startswith("ivrw:") and key[5:].isdigit():
            ivr[int(key[5:])] = (row.created_at, spent)
        elif key.startswith("practice-w:") and key[11:].isdigit():
            practice[int(key[11:])] = (row.created_at, spent)
    if ivr:
        orgs = dict((await session.execute(select(ProductIvrCallModel.id, ProductIvrCallModel.org_id).where(ProductIvrCallModel.id.in_(list(ivr))))).all())
        out += [{"at": at, "org": orgs.get(i), "product": "ivr", "cost": spent} for i, (at, spent) in ivr.items()]
    if practice:
        orgs = dict((await session.execute(select(ProductPracticeChargeModel.run_id, ProductWorkspaceModel.live_org_id)
                                           .join(ProductWorkspaceModel, ProductPracticeChargeModel.workspace_id == ProductWorkspaceModel.id)
                                           .where(ProductPracticeChargeModel.run_id.in_(list(practice))))).all())
        out += [{"at": at, "org": orgs.get(i), "product": "voice", "cost": spent} for i, (at, spent) in practice.items()]
    return out


def _sum(sold: list[dict], paid: list[dict]) -> dict:
    revenue, cost = sum(x["revenue"] for x in sold), sum(x["cost"] for x in paid)
    return {"calls": len(sold), "minutes": round(sum(x["minutes"] for x in sold), 2), "revenue": round(revenue, 2), "cost": round(cost, 2), "margin": round(revenue - cost, 2)}


async def credit_cover(session: AsyncSession, r: ProductResellerModel, subs: list[ProductWorkspaceModel]) -> dict:
    """What customers hold, what those minutes will cost the company, and what its own wallet has."""
    boss = await _own_org(session, r)
    price = await wholesale_rate(session, r)
    held = need = 0.0
    for w in subs:
        org = await session.get(OrganizationModel, w.live_org_id, populate_existing=True)
        balance, rate = max(float(org.balance or 0.0), 0.0), float(org.billing_rate or r.default_rate or 0.0)
        if rate > 0:
            held += balance
            need += balance / rate * price
    have = float(boss.balance or 0.0)
    return {"balance": round(have, 2), "overdraft": bool(boss.allow_overdraft), "held": round(held, 2), "need": round(need, 2),
            "short": 0.0 if boss.allow_overdraft else round(max(need - max(have, 0.0), 0.0), 2)}


def _price_card(steps: list[dict] | None, pulse: int, flat: float | None, balance: float, kept: float | None) -> dict:
    """One price list: the price per minute now and every step, priced on the billing cycle in use."""
    out = [{"from": float(s["from"]), "price": round(step_price(s, pulse), 4), "current": False} for s in (steps or [])]
    now = flat
    if out:
        reached = [i for i, s in enumerate(out) if balance + 1e-9 >= s["from"]]
        at = reached[-1] if reached else 0
        now = out[at]["price"]
        if kept is not None and kept < now:  # the cheapest step reached is kept as the balance goes down
            now = kept
            at = next((i for i, s in enumerate(out) if abs(s["price"] - kept) < 1e-9), at)
        out[at]["current"] = True
    return {"rate": None if now is None else round(float(now), 4), "pulse": pulse, "steps": out}


async def price_lists(session: AsyncSession, r: ProductResellerModel) -> tuple[dict, dict]:
    """(what the company pays us, what it charges its customers), for AI voice and IVR."""
    org = await _own_org(session, r)
    balance = float(org.balance or 0.0)
    voice_pulse, ivr_pulse = org.wholesale_pulse or 60, org.wholesale_ivr_pulse or 60
    pay = {"voice": _price_card(org.wholesale_slabs, voice_pulse, await wholesale_rate(session, r), balance, org.wholesale_rate if org.wholesale_slabs else None),
           "ivr": _price_card(org.wholesale_ivr_slabs, ivr_pulse, await ivr_wholesale_rate(session, r), balance, org.wholesale_ivr_rate)}
    # A customer's step depends on the customer's own wallet, so the list shows the starting price.
    charge = {"voice": _price_card(r.voice_slabs, r.voice_pulse or 60, r.default_rate, 0.0, None),
              "ivr": _price_card(r.ivr_slabs, r.ivr_pulse or 60, ivr_mod.rate_per_minute(r.ivr_pulse or 60), 0.0, None)}
    return pay, charge


async def overview(session: AsyncSession, r: ProductResellerModel, days: int) -> dict:
    now = datetime.now(UTC)
    end = now + timedelta(minutes=1)
    start = datetime(now.year, now.month, now.day, tzinfo=UTC) - timedelta(days=days - 1)
    before = start - timedelta(days=days)
    subs = await customers(session, r)
    org = await _own_org(session, r)
    sold = await sales(session, subs, start, end)
    paid = await costs(session, org.id, start, end)
    last_sold = await sales(session, subs, before, start)
    last_paid = await costs(session, org.id, before, start)

    by_day = {}
    for n in range(days):
        day = (start + timedelta(days=n)).strftime("%Y-%m-%d")
        by_day[day] = {"day": day, "revenue": 0.0, "cost": 0.0, "margin": 0.0, "voice": 0.0, "ivr": 0.0}
    for x in sold:
        d = by_day.get(x["at"].strftime("%Y-%m-%d"))
        if d:
            d["revenue"] += x["revenue"]
            d[x["product"]] += x["minutes"]
    for x in paid:
        d = by_day.get(x["at"].strftime("%Y-%m-%d"))
        if d:
            d["cost"] += x["cost"]
    for d in by_day.values():
        d["margin"] = d["revenue"] - d["cost"]

    rows = []
    for w in subs:
        mine = _sum([x for x in sold if x["org"] == w.live_org_id], [x for x in paid if x["org"] == w.live_org_id])
        o = await session.get(OrganizationModel, w.live_org_id)
        rows.append({"id": w.public_id, "name": w.name, "balance": round(float(o.balance or 0.0), 2), "paused": bool(w.suspended), "sub": w.parent_workspace_id is not None,
                     "joined": w.created_at, **mine})
    main = [x for x in rows if not x["sub"]]
    joined = lambda x: x["joined"] is not None and x["joined"].replace(tzinfo=x["joined"].tzinfo or UTC) >= start

    online = (await session.scalars(select(ProductPaymentModel).where(
        ProductPaymentModel.via_workspace_id == r.workspace_id, ProductPaymentModel.kind == "reseller", ProductPaymentModel.status == "paid",
        ProductPaymentModel.created_at >= start))).all()
    claims = (await session.scalars(select(ProductPayClaimModel).where(ProductPayClaimModel.to_workspace_id == r.workspace_id))).all()
    credited = [c for c in claims if c.status == "credited" and c.decided_at is not None and c.decided_at.replace(tzinfo=c.decided_at.tzinfo or UTC) >= start]

    ws = await session.get(ProductWorkspaceModel, r.workspace_id)
    own = await bl.usage_entries(session, ws.live_org_id, start, end) + await bl.practice_entries(session, ws, start, end)
    pay, charge = await price_lists(session, r)
    rnd = lambda d: {k: round(v, 2) if isinstance(v, float) else v for k, v in d.items()}
    return {
        "currency": config.CURRENCY, "days": days,
        "wallet": await credit_cover(session, r, subs),
        "pay": pay, "charge": charge,
        "totals": _sum(sold, paid), "previous": _sum(last_sold, last_paid),
        "by_day": [rnd(d) for d in by_day.values()],
        "by_product": [{"product": p, **_sum([x for x in sold if x["product"] == p], [x for x in paid if x["product"] == p])} for p in PRODUCTS],
        "top": [{k: x[k] for k in ("id", "name", "calls", "minutes", "revenue", "cost", "margin", "balance", "paused")}
                for x in sorted(rows, key=lambda x: (-x["revenue"], -x["balance"], x["name"]))[:5]],
        "customers": {"total": len(main), "active": sum(1 for x in rows if x["calls"]), "new": sum(1 for x in main if joined(x)),
                      "paused": sum(1 for x in main if x["paused"]), "empty": sum(1 for x in main if x["balance"] <= 0)},
        "money_in": {"amount": round(sum(p.amount for p in online) + sum(float(c.decided_amount or c.amount) for c in credited), 2),
                     "count": len(online) + len(credited), "waiting": sum(1 for c in claims if c.status == "pending")},
        "own": rnd({"minutes": float(sum(e["minutes"] for e in own)), "value": float(sum(e["value"] for e in own))}),
    }
