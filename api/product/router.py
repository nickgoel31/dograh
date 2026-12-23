import uuid

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.db.models import UserModel
from api.db.product_models import ProductResellerModel, ProductUserProfileModel
from api.product import config, emailer, pixels, rollout, totp
from api.product.deps import Ctx, get_ctx, get_session, get_user_only
from api.product.errors import product_error
from api.product.ids import user_public_id
from api.product.roles import MATRIX, Role
from api.product.schemas import (
    LoginBody,
    MeOut,
    SetupOut,
    SignupBody,
    UserOut,
    WorkspaceCreateBody,
    WorkspaceOut,
)
from api.product.service import (
    create_workspace,
    default_view,
    get_display_name,
    list_workspaces,
)
from api.utils import rate_limit
from api.utils.auth import create_jwt_token, hash_password, verify_password

router = APIRouter(prefix="/product", tags=["product"])

# Computed once so login timing doesn't reveal whether an email exists.
_DUMMY_HASH = hash_password("timing-equalisation")


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _set_session(response: Response, user: UserModel) -> None:
    token = create_jwt_token(user.id, user.email or "", "admin", False)
    response.set_cookie(
        config.SESSION_COOKIE_NAME,
        token,
        max_age=config.SESSION_MAX_AGE_SECONDS,
        httponly=True,
        secure=config.SESSION_COOKIE_SECURE,
        samesite=config.SESSION_COOKIE_SAMESITE,
        path="/",
    )


def _is_admin(user: UserModel) -> bool:
    from api.product.admin_router import is_admin

    return is_admin(user)


def _ws_out(w, role: str) -> WorkspaceOut:
    from api.product.subaccounts import products_of

    sub = w.parent_workspace_id is not None
    return WorkspaceOut(id=w.public_id, name=w.name, role=role, sub_account=sub, sees_wallet=not sub or bool(w.show_wallet), sees_pricing=not sub or bool(w.show_pricing), products=products_of(w),
                        support_email=w.contact_email, support_phone=w.contact_phone)


async def _me(session: AsyncSession, user: UserModel, workspace_id: str | None, env: str) -> MeOut:
    views = await list_workspaces(session, user.id)
    cur = next((v for v in views if v.workspace.public_id == workspace_id), None) or default_view(views)
    from api.product.privacy import branding_for

    brand = await branding_for(session, cur.workspace)
    own = await session.get(ProductResellerModel, cur.workspace.id)
    home = await session.scalar(select(ProductUserProfileModel.home_product).where(ProductUserProfileModel.user_id == user.id))
    await session.commit()
    return MeOut(
        branding=brand,
        user=UserOut(
            id=user_public_id(user.provider_id),
            email=user.email,
            name=await get_display_name(session, user.id),
        ),
        workspaces=[
            _ws_out(v.workspace, v.role) for v in views
        ],
        current_workspace=_ws_out(cur.workspace, cur.role),
        environment=env,
        permissions=sorted(p.value for p in MATRIX[Role(cur.role)]),
        plan="free",
        feature_flags={"sso": False, "ip_allowlist": False, "voice_cloning": False},
        brand=config.PRODUCT_NAME,
        is_admin=_is_admin(user),
        reseller=own.status if own is not None else None,
        home_product=home,
        device=await pixels.is_device_account(session, user.id),
    )


class AttributionBody(BaseModel):
    source: str | None = Field(default=None, max_length=80)
    medium: str | None = Field(default=None, max_length=80)
    campaign: str | None = Field(default=None, max_length=120)
    content: str | None = Field(default=None, max_length=120)
    term: str | None = Field(default=None, max_length=120)
    landing: str | None = Field(default=None, max_length=300)
    referrer: str | None = Field(default=None, max_length=300)


@router.post("/auth/attribution")
async def save_attribution(body: AttributionBody, who: tuple = Depends(get_user_only)):
    """Remember which ad or page brought this new account (utm tags from the page they arrived on). First touch wins; only for accounts made in the last 3 days."""
    from datetime import UTC, datetime, timedelta

    session, user = who
    created = user.created_at.replace(tzinfo=UTC) if user.created_at and user.created_at.tzinfo is None else user.created_at
    profile = await session.get(ProductUserProfileModel, user.id)
    if profile is None or profile.signup_attribution or (created and created < datetime.now(UTC) - timedelta(days=3)):
        return {"saved": False}
    data = {k: (v.strip().lower() if k in ("source", "medium") else v.strip()) for k, v in body.model_dump().items() if v and v.strip()}
    if not data:
        return {"saved": False}
    profile.signup_attribution = data
    await session.commit()
    return {"saved": True}


@router.post("/auth/signup", response_model=MeOut)
async def signup(
    body: SignupBody,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
    mailer: emailer.Mailer = Depends(emailer.get_mailer),
):
    await rate_limit.enforce(
        f"psignup:{_client_ip(request)}", 10, 3600, "Too many sign-up attempts. Try again later."
    )
    email = body.email.lower()
    from api.product.admin_router import admin_emails

    if email in admin_emails() or await session.scalar(select(UserModel.id).where(UserModel.email == email).limit(1)):
        raise product_error(
            400,
            "signup_failed",
            "We couldn't create that account. If you already have one, sign in instead.",
        )
    user = UserModel(
        provider_id=f"usr_{uuid.uuid4().hex}",
        email=email,
        password_hash=hash_password(body.password),
        role="admin",
    )
    session.add(user)
    await session.flush()
    session.add(ProductUserProfileModel(user_id=user.id, display_name=body.name))
    ws = await create_workspace(session, user, body.workspace_name or f"{body.name}'s workspace")
    from api.product import resellers

    site = await resellers.find_by_host(session, request.headers.get("x-forwarded-host") or request.headers.get("host"))
    if site is not None:  # signed up on a reseller's own site: this customer belongs to them
        await resellers.attach_customer(session, ws, site)
    if mailer.enabled and site is None:  # a company's own customer hears from the company, never from us
        from api.product.account_router import send_verification

        await send_verification(session, mailer, user)
        shop = site.brand_name if site is not None else config.PRODUCT_NAME
        await mailer.send(email, f"Welcome to {shop}", f"Welcome, {body.name}! Your account is ready: {emailer.app_url()}/",
                          emailer.wrap(f"Welcome, {body.name}", "<p>Your account is ready. Build an agent or a phone menu, connect a number, and take your first call. If you need help, the chat bubble in the corner answers any time.</p>",
                                       ("Open your account", f"{emailer.app_url()}/")))
    await session.commit()
    _set_session(response, user)
    return await _me(session, user, None, config.DEFAULT_ENVIRONMENT)


@router.post("/auth/login", response_model=MeOut | SetupOut)
async def login(
    body: LoginBody,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
):
    msg = "Too many attempts. Try again in a few minutes."
    await rate_limit.enforce(f"plogin:ip:{_client_ip(request)}", 30, 300, msg)
    await rate_limit.enforce(f"plogin:{body.email.lower()}", 10, 300, msg)
    user = await session.scalar(select(UserModel).where(UserModel.email == body.email.lower()))
    if not user or not user.password_hash:
        verify_password(body.password, _DUMMY_HASH)
        raise product_error(401, "bad_credentials", "That email or password isn't right.")
    if not verify_password(body.password, user.password_hash):
        raise product_error(401, "bad_credentials", "That email or password isn't right.")
    profile = await session.get(ProductUserProfileModel, user.id)
    if profile is not None and profile.totp_enabled:
        if not body.code:
            raise product_error(401, "two_factor_required", "Enter the 6-digit code from your authenticator app.")
        if not totp.verify(profile.totp_secret or "", body.code):
            raise product_error(401, "bad_code", "That code isn't right. Check your authenticator app and try again.")
    if await rollout.is_held_back(session, user):  # an existing customer who hasn't been switched on for the new experience
        raise product_error(403, "not_enabled", rollout.NOT_ENABLED)
    from api.product import resellers

    site = await resellers.find_by_host(session, request.headers.get("x-forwarded-host") or request.headers.get("host"))
    if not await resellers.may_sign_in(session, user, site):  # an account only opens on its own site; same answer as a wrong password
        raise product_error(401, "bad_credentials", "That email or password isn't right.")
    from api.product import security

    if await security.sso_workspace(session, user.email or ""):
        raise product_error(403, "sso_required", "Your company signs in with Google. Use “Continue with Google” instead.")
    from api.product import temp_password

    temp = await temp_password.pending(session, user.id)
    if temp is not None:  # nothing is signed in until they have a password of their own
        if temp_password.expired(temp):
            raise product_error(401, "temp_expired", "That temporary password has expired. Ask for a new one.")
        if not body.new_password:
            raise product_error(403, "password_change_required", "Choose a new password to continue.")
        if body.new_password == body.password:
            raise product_error(400, "same_password", "Choose a password that is different from the temporary one.")
        user.password_hash = hash_password(body.new_password)
        await temp_password.clear(session, user.id)
        await session.commit()
    _set_session(response, user)
    if not await list_workspaces(session, user.id):  # an existing account that hasn't been brought over yet
        return SetupOut(user=UserOut(id=user_public_id(user.provider_id), email=user.email, name=await get_display_name(session, user.id)))
    return await _me(session, user, None, config.DEFAULT_ENVIRONMENT)


@router.post("/auth/logout")
async def logout(response: Response):
    response.delete_cookie(config.SESSION_COOKIE_NAME, path="/")
    return {"ok": True}


@router.get("/me", response_model=MeOut)
async def me(ctx: Ctx = Depends(get_ctx)):
    return await _me(ctx.session, ctx.user, ctx.workspace.public_id, ctx.environment)


@router.get("/workspaces", response_model=list[WorkspaceOut])
async def workspaces(base=Depends(get_user_only)):
    session, user = base
    return [
        WorkspaceOut(id=v.workspace.public_id, name=v.workspace.name, role=v.role)
        for v in await list_workspaces(session, user.id)
    ]


@router.post("/workspaces", response_model=WorkspaceOut)
async def new_workspace(body: WorkspaceCreateBody, base=Depends(get_user_only)):
    session, user = base
    ws = await create_workspace(session, user, body.name)
    await session.commit()
    return WorkspaceOut(id=ws.public_id, name=ws.name, role=Role.OWNER.value)
