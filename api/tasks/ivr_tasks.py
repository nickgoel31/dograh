"""IVR calls: the time limit (a goodbye, then hang-up) and the hard cut (the line is dropped)."""

from typing import Dict

from loguru import logger
from sqlalchemy import select

from api.db import db_client
from api.db.product_models import ProductIvrCallModel, ProductIvrModel
from api.product import ivr as ivr_mod

# A call that ended on its own, or that an AI agent took over (the agent has its own maximum length), is left alone.
LEFT_ALONE = {"hangup", "agent", "time_limit", "hard_cut"}


async def ivr_time_limit(ctx: Dict, call_uuid: str, pid: str, base: str, hard: bool = False) -> None:
    """Runs when a menu call has lasted its time limit: the caller hears the goodbye, then the call ends, even if they are silent."""
    async with db_client.async_session() as session:
        call = await session.scalar(select(ProductIvrCallModel).where(ProductIvrCallModel.call_uuid == call_uuid))
        ivr = await session.scalar(select(ProductIvrModel).where(ProductIvrModel.public_id == pid))
        if call is None or ivr is None or call.outcome in LEFT_ALONE:
            return
        s = ivr_mod.settings_of(ivr)
        left = ivr_mod.hard_left(call, s) if hard else ivr_mod.soft_left(call, s)
        if left is None or left > 3 or call.ended_at is not None:  # the limit was removed or made longer since the call began
            return
        config_id, org_id, uuid = call.config_id, call.org_id, call.call_uuid  # read before saving: a commit expires loaded values on the platform's sessions
        node = next((e["node"] for e in reversed(call.trail or []) if e.get("node")), "")
        if hard:  # no goodbye: the line is dropped. A message being recorded is kept (the recording is saved when the line drops)
            from api.product import ivr_engine as eng

            if any(e.get("event") == "hard_cut" for e in (call.trail or [])):
                return
            st = eng.Step(then={"kind": "hangup"}, trail=[node] if node else [])
            was = call.outcome
            ivr_mod._log(call, st, "hard_cut")
            call.outcome = "voicemail" if was == "voicemail" else "hard_cut"
            await session.commit()
    if hard:
        try:
            from api.services.telephony.factory import get_telephony_provider_by_id

            await (await get_telephony_provider_by_id(config_id, org_id)).hangup_call(uuid)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"IVR hard cut: could not drop call {uuid}: {e}")
        return
    url = ivr_mod.make_url(base, pid)("input", node, 0)  # the normal next-step address: past the limit it says goodbye and hangs up
    try:
        from api.services.telephony.factory import get_telephony_provider_by_id

        provider = await get_telephony_provider_by_id(config_id, org_id)
        try:
            await provider.redirect_call(uuid, url)
        except Exception as e:  # noqa: BLE001  the goodbye could not be played: end the call anyway
            logger.warning(f"IVR time limit: could not redirect call {uuid}: {e}")
            await provider.hangup_call(uuid)
    except Exception as e:  # noqa: BLE001  a call that already ended, or a provider hiccup, must not crash the worker
        logger.warning(f"IVR time limit: could not stop call {uuid}: {e}")
