from fastapi import APIRouter
from loguru import logger
from pydantic import BaseModel

from api.routes.agent_stream import router as agent_stream_router
from api.routes.auth import router as auth_router
from api.routes.campaign import router as campaign_router
from api.routes.credentials import router as credentials_router
from api.routes.crm_credentials import router as crm_credentials_router
from api.routes.folder import router as folder_router
from api.routes.knowledge_base import router as knowledge_base_router
from api.routes.node_types import router as node_types_router
from api.routes.organization import router as organization_router
from api.routes.organization_usage import router as organization_usage_router
from api.routes.public_agent import router as public_agent_router
from api.routes.public_download import router as public_download_router
from api.routes.public_embed import router as public_embed_router
from api.routes.reports import router as reports_router
from api.routes.reseller import router as reseller_router
from api.routes.s3_signed_url import router as s3_router
from api.routes.service_keys import router as service_keys_router
from api.routes.superuser import router as superuser_router
from api.routes.telephony import router as telephony_router
from api.routes.tool import router as tool_router
from api.routes.turn_credentials import router as turn_credentials_router
from api.routes.user import router as user_router
from api.routes.webrtc_signaling import router as webrtc_signaling_router
from api.routes.workflow import router as workflow_router
from api.routes.workflow_embed import router as workflow_embed_router
from api.routes.workflow_recording import router as workflow_recording_router
from api.routes.workflow_text_chat import router as workflow_text_chat_router
from api.routes.whatsapp_webhook import router as whatsapp_webhook_router
from api.routes.whatsapp_logs import router as whatsapp_logs_router
from api.product.agents_router import router as product_agents_router
from api.product.calls_router import router as product_calls_router
from api.product.conversations_router import router as product_conversations_router
from api.product.billing_router import router as product_billing_router
from api.product.campaigns_router import router as product_campaigns_router
from api.product.home_router import router as product_home_router
from api.product.analytics_router import router as product_analytics_router
from api.product.labs_router import router as product_lab_router
from api.product.handoff_router import router as product_handoff_router
from api.product.import_router import router as product_import_router
from api.product.knowledge_router import router as product_knowledge_router
from api.product.notifications import router as product_notifications_router
from api.product.tools_router import router as product_tools_router
from api.product.numbers_router import router as product_numbers_router
from api.product.voices_router import router as product_voices_router
from api.product.pixels_router import admin as product_pixels_admin_router
from api.product.pixels_router import router as product_pixels_router
from api.product.followups_router import router as product_followups_router
from api.product.subaccounts_router import router as product_subaccounts_router
from api.product.reseller_pay_router import router as product_reseller_pay_router
from api.product.reseller_router import router as product_reseller_router
from api.product.manual_pay_router import router as product_manual_pay_router
from api.product.ivr_campaigns_router import router as product_ivr_campaigns_router
from api.product.ivr_router import public as ivr_callbacks_router
from api.product.ivr_router import router as product_ivr_router
from api.product.swarvo_tts_router import router as product_swarvo_tts_router
from api.product.support_bot_router import bot as support_bot_router
from api.product.support_bot_router import router as product_support_router
from api.product.router import router as product_router
from api.services.integrations import all_routers

router = APIRouter(
    tags=["main"],
    responses={404: {"description": "Not found"}},
)

router.include_router(telephony_router)
router.include_router(superuser_router)
router.include_router(workflow_router)
router.include_router(workflow_text_chat_router)
router.include_router(user_router)
router.include_router(campaign_router)
router.include_router(credentials_router)
router.include_router(crm_credentials_router)
router.include_router(tool_router)
router.include_router(organization_router)
router.include_router(s3_router)
router.include_router(service_keys_router)
router.include_router(organization_usage_router)
router.include_router(reports_router)
router.include_router(webrtc_signaling_router)
router.include_router(turn_credentials_router)
router.include_router(public_embed_router)
router.include_router(public_agent_router)
router.include_router(public_download_router)
router.include_router(workflow_embed_router)
router.include_router(knowledge_base_router)
router.include_router(workflow_recording_router)
router.include_router(folder_router)
router.include_router(auth_router)
router.include_router(node_types_router)
router.include_router(agent_stream_router)
router.include_router(whatsapp_webhook_router)
router.include_router(whatsapp_logs_router)
router.include_router(reseller_router)
router.include_router(product_router)
router.include_router(product_agents_router)
router.include_router(product_voices_router)
router.include_router(product_pixels_router)
router.include_router(product_ivr_router)
router.include_router(product_ivr_campaigns_router)
from api.product.embed_router import router as product_embed_router  # noqa: E402
router.include_router(product_embed_router)
router.include_router(product_followups_router)
router.include_router(product_subaccounts_router)
router.include_router(product_reseller_router)
router.include_router(product_manual_pay_router)
router.include_router(product_reseller_pay_router)
router.include_router(ivr_callbacks_router)
router.include_router(product_support_router)
router.include_router(support_bot_router)
router.include_router(product_pixels_admin_router)
router.include_router(product_swarvo_tts_router)
router.include_router(product_calls_router)
router.include_router(product_conversations_router)
router.include_router(product_numbers_router)
router.include_router(product_billing_router)
from api.product.developers_router import ops_router as product_ops_router, router as product_developers_router  # noqa: E402
from api.product.help_router import router as product_help_router  # noqa: E402
from api.product.public_api import router as product_public_router  # noqa: E402
from api.product.team_router import router as product_team_router  # noqa: E402
from api.product.widget_router import router as product_widget_router  # noqa: E402
from api.product.google_auth import router as product_google_router  # noqa: E402
from api.product.mobile_google import router as product_mobile_google_router  # noqa: E402
from api.product.fcm import router as product_fcm_router  # noqa: E402
from api.product.contacts_router import router as product_contacts_router  # noqa: E402
from api.product.flowtry_router import router as product_flowtry_router  # noqa: E402
from api.product.mynumber_router import mobile as product_mobile_router, router as product_mynumber_router  # noqa: E402
from api.product.assistant_router import router as product_assistant_router  # noqa: E402
from api.product.chat_agents_router import router as product_chat_agents_router  # noqa: E402
from api.product.chat_router import chat_js as product_chat_js_router, hooks as product_chat_hooks_router, public as product_chat_public_router, router as product_chat_router  # noqa: E402
from api.product.kyc_router import hooks_router as product_kyc_hooks_router, ops_router as product_kyc_ops_router, router as product_kyc_router  # noqa: E402
from api.product.connectors_router import hooks as product_connector_hooks_router, router as product_connectors_router  # noqa: E402
from api.product.integrations_router import hooks as product_calendar_hooks_router, router as product_integrations_router  # noqa: E402
from api.product.phonetest_router import router as product_phonetest_router  # noqa: E402
from api.product.verify_router import router as product_verify_router  # noqa: E402
from api.product.admin_router import router as product_admin_router  # noqa: E402
from api.product.profile_router import router as product_profile_router  # noqa: E402
from api.product.account_router import router as product_account_router  # noqa: E402
from api.product.public_info_router import router as product_public_info_router  # noqa: E402
from api.product.live_router import router as product_live_router  # noqa: E402
from api.product.setup_router import router as product_setup_router  # noqa: E402
from api.product.oauth_router import router as product_oauth_router  # noqa: E402
from api.product.platform_admin_router import router as product_platform_admin_router  # noqa: E402
from api.product.support_lookup_router import router as product_support_lookup_router  # noqa: E402

for _r in (product_platform_admin_router, product_support_lookup_router, product_oauth_router, product_setup_router, product_live_router, product_public_info_router, product_developers_router, product_ops_router, product_help_router, product_public_router, product_team_router, product_widget_router, product_google_router, product_account_router, product_phonetest_router, product_integrations_router, product_calendar_hooks_router, product_connectors_router, product_connector_hooks_router, product_assistant_router, product_verify_router, product_admin_router, product_profile_router, product_kyc_router, product_kyc_ops_router, product_kyc_hooks_router, product_chat_agents_router, product_chat_router, product_chat_js_router, product_chat_public_router, product_chat_hooks_router, product_contacts_router, product_flowtry_router, product_mobile_router, product_mobile_google_router, product_fcm_router, product_mynumber_router,
           product_analytics_router, product_lab_router, product_handoff_router, product_import_router, product_campaigns_router, product_home_router, product_knowledge_router, product_notifications_router, product_tools_router):
    router.include_router(_r)


for _integration_router in all_routers():
    router.include_router(_integration_router)


class HealthResponse(BaseModel):
    status: str
    version: str
    backend_api_endpoint: str
    deployment_mode: str
    auth_provider: str
    turn_enabled: bool
    force_turn_relay: bool


@router.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    from api.constants import (
        APP_VERSION,
        AUTH_PROVIDER,
        DEPLOYMENT_MODE,
        FORCE_TURN_RELAY,
        TURN_SECRET,
    )
    from api.utils.common import get_backend_endpoints

    logger.debug("Health endpoint called")
    backend_endpoint, _ = await get_backend_endpoints()
    return HealthResponse(
        status="ok",
        version=APP_VERSION,
        backend_api_endpoint=backend_endpoint,
        deployment_mode=DEPLOYMENT_MODE,
        auth_provider=AUTH_PROVIDER,
        turn_enabled=bool(TURN_SECRET),
        force_turn_relay=FORCE_TURN_RELAY,
    )
