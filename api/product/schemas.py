from pydantic import BaseModel, EmailStr, Field


class SignupBody(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    name: str = Field(min_length=1, max_length=120)
    workspace_name: str | None = Field(default=None, max_length=120)


class LoginBody(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)
    code: str | None = Field(default=None, max_length=8)  # six-digit code, when two-step sign-in is on
    new_password: str | None = Field(default=None, min_length=8, max_length=128)  # replaces a temporary password


class WorkspaceCreateBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class UserOut(BaseModel):
    id: str
    email: str | None
    name: str | None


class WorkspaceOut(BaseModel):
    id: str
    name: str
    role: str
    sub_account: bool = False  # runs under a parent account
    sees_wallet: bool = True  # false for a sub-account that may not see the wallet and billing
    sees_pricing: bool = True  # false for a sub-account that may not see prices per call or per minute
    products: list[str] = ["voice", "chat", "ivr", "api"]  # what this workspace may use; a sub-account can be given fewer
    support_email: str | None = None  # who to contact for help, set by the main account or company that runs this workspace
    support_phone: str | None = None


class BrandingOut(BaseModel):
    name: str | None = None
    color: str | None = None
    logo: str | None = None
    accent: str | None = None  # a reseller's second colour
    support_email: str | None = None
    support_phone: str | None = None
    powered_by: bool = False  # a reseller's site shows "Powered by" in its footer
    reseller: bool = False  # this account is on a reseller's site


class MeOut(BaseModel):
    branding: BrandingOut | None = None
    user: UserOut
    workspaces: list[WorkspaceOut]
    current_workspace: WorkspaceOut
    environment: str
    permissions: list[str]
    plan: str
    feature_flags: dict[str, bool]
    brand: str
    is_admin: bool = False  # the platform owner: the app shows the Admin area
    reseller: str | None = None  # this account is itself a reseller account: its status (pending | active | suspended)
    home_product: str | None = None  # "api": the app opens on the Swarvo API
    device: bool = False  # a Swarvo Pixel's own account: no phone numbers, campaigns or WhatsApp check


class SetupOut(BaseModel):
    """Signed in, but not in a workspace yet: the app shows the "bring over your organization or start fresh" screen."""

    setup_required: bool = True
    user: UserOut
