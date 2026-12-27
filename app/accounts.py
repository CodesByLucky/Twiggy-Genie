from __future__ import annotations

from hashlib import sha256
from secrets import token_urlsafe
from time import time
from typing import Annotated, Literal
from uuid import uuid4

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
    model_validator,
)
from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    Float,
    ForeignKey,
    Integer,
    String,
    delete,
    select,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.constants import ALLERGENS, CITIES, CITY_CENTRES
from app.db import Base, get_db, lock_user

Diet = Literal["veg", "nonveg", "jain", "eggetarian"]
SESSION_TTL_SECONDS = 24 * 60 * 60

router = APIRouter(tags=["Accounts"])
bearer = HTTPBearer(auto_error=False)
password_hasher = PasswordHasher(time_cost=2, memory_cost=32 * 1024, parallelism=1)
# Match the cost of a real password check when the email has no account.
dummy_password_hash = password_hasher.hash(token_urlsafe(32))


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("diet IN ('veg', 'nonveg', 'jain', 'eggetarian')", name="ck_users_diet"),
        CheckConstraint("default_budget > 0", name="ck_users_default_budget"),
        CheckConstraint("profile_revision >= 0", name="ck_users_profile_revision"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    city: Mapped[str | None] = mapped_column(String(50))
    address: Mapped[str | None] = mapped_column(String(500))
    lat: Mapped[float | None] = mapped_column(Float)
    lng: Mapped[float | None] = mapped_column(Float)
    diet: Mapped[str] = mapped_column(String(10), default="nonveg")
    allergens: Mapped[list[str]] = mapped_column(JSON, default=list)
    default_budget: Mapped[int | None] = mapped_column(Integer)
    profile_revision: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")


class AuthSession(Base):
    __tablename__ = "auth_sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[int] = mapped_column(BigInteger)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: Annotated[str, Field(min_length=1, max_length=128)]


class SignupRequest(LoginRequest):
    password: Annotated[str, Field(min_length=12, max_length=128)]


class ProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    city: str | None = Field(default=None, min_length=1, max_length=50)
    address: str | None = Field(default=None, min_length=1, max_length=500)
    lat: float | None = Field(default=None, strict=True, ge=-90, le=90)
    lng: float | None = Field(default=None, strict=True, ge=-180, le=180)
    diet: Diet
    allergens: list[str] = Field(max_length=len(ALLERGENS))
    default_budget: int | None = Field(
        default=None,
        strict=True,
        gt=0,
        le=2_147_483_647,
        validation_alias=AliasChoices("default_budget", "budget"),
    )

    @field_validator("diet", mode="before")
    @classmethod
    def normalize_diet(cls, value: object) -> object:
        if isinstance(value, str):
            normalized = value.strip().casefold()
            return "veg" if normalized == "vegetarian" else normalized
        return value

    @field_validator("city", "address", mode="before")
    @classmethod
    def strip_text(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("city")
    @classmethod
    def normalize_city(cls, value: str | None) -> str | None:
        if value is None:
            return None
        for city in CITIES:
            if value.casefold() == city.casefold():
                return city
        raise ValueError("City is outside the Twiggy service area")

    @field_validator("allergens")
    @classmethod
    def normalize_allergens(cls, values: list[str]) -> list[str]:
        allergens = {value.strip().casefold() for value in values}
        if not allergens.issubset(ALLERGENS):
            raise ValueError("Allergens must use the catalogue allergen names")
        return sorted(allergens)

    @model_validator(mode="after")
    def validate_address_coordinates(self) -> ProfileUpdate:
        if (self.lat is None) != (self.lng is None):
            raise ValueError("Latitude and longitude must be provided together")
        if self.lat is not None and (self.city is None or self.address is None):
            raise ValueError("Coordinates require a city and delivery address")
        return self


class ProfileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    city: str | None
    address: str | None
    lat: float | None
    lng: float | None
    diet: Diet
    allergens: list[str]
    default_budget: int | None


class EvalProfile(ProfileUpdate):
    city: str = Field(min_length=1, max_length=50)
    diet: Literal["veg", "vegetarian", "jain", "nonveg", "eggetarian"]
    default_budget: int | None = Field(
        default=None,
        strict=True,
        gt=0,
        le=2_147_483_647,
        validation_alias=AliasChoices("budget", "default_budget"),
    )

    @model_validator(mode="before")
    @classmethod
    def default_eval_address(cls, value: object) -> object:
        if (
            isinstance(value, dict)
            and value.get("address") is None
            and isinstance(value.get("city"), str)
        ):
            return {**value, "address": f"Evaluation delivery, {value['city'].strip()} city centre"}
        return value


class EvalTokenResponse(BaseModel):
    token: str


class SessionResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = SESSION_TTL_SECONDS
    profile: ProfileResponse


DbSession = Annotated[Session, Depends(get_db)]


def _token_hash(token: str) -> str:
    return sha256(token.encode("utf-8")).hexdigest()


def _unauthorized(detail: str = "Valid credentials are required") -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def authenticate_token(db: Session, token: str) -> AuthSession:
    if len(token) != 43:
        raise _unauthorized()
    auth = db.get(AuthSession, _token_hash(token))
    if auth is None or auth.expires_at <= int(time()):
        raise _unauthorized()
    return auth


def _active_session(
    db: DbSession,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> AuthSession:
    if credentials is None:
        raise _unauthorized()
    return authenticate_token(db, credentials.credentials)


ActiveSession = Annotated[AuthSession, Depends(_active_session)]


def get_current_user(db: DbSession, auth: ActiveSession) -> User:
    user = db.get(User, auth.user_id)
    if user is None:
        raise _unauthorized()
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def _new_session(db: Session, user: User, response: Response) -> SessionResponse:
    token = token_urlsafe(32)
    now = int(time())
    db.execute(
        delete(AuthSession).where(AuthSession.user_id == user.id, AuthSession.expires_at <= now)
    )
    db.add(
        AuthSession(
            token_hash=_token_hash(token), user_id=user.id, expires_at=now + SESSION_TTL_SECONDS
        )
    )
    result = SessionResponse(access_token=token, profile=ProfileResponse.model_validate(user))
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return result


@router.post("/eval/token")
def create_eval_token(payload: EvalProfile, response: Response, db: DbSession) -> EvalTokenResponse:
    values = payload.model_dump()
    values["address"] = payload.address or f"Evaluation delivery, {payload.city} city centre"
    if payload.lat is None:
        values["lat"], values["lng"] = CITY_CENTRES[payload.city]
    user = User(
        id=str(uuid4()),
        email=f"eval-{uuid4().hex}@twiggy.invalid",
        password_hash=password_hasher.hash(token_urlsafe(32)),
        **values,
    )
    db.add(user)
    db.flush()
    session = _new_session(db, user, response)
    return EvalTokenResponse(token=session.access_token)


@router.post("/auth/signup", status_code=status.HTTP_201_CREATED)
def signup(payload: SignupRequest, response: Response, db: DbSession) -> SessionResponse:
    user = User(
        id=str(uuid4()),
        email=payload.email.casefold(),
        password_hash=password_hasher.hash(payload.password),
    )
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        if db.scalar(select(User.id).where(User.email == user.email)) is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Email is already registered") from None
        raise
    return _new_session(db, user, response)


@router.post("/auth/login")
def login(payload: LoginRequest, response: Response, db: DbSession) -> SessionResponse:
    user = db.scalar(select(User).where(User.email == payload.email.casefold()))
    try:
        password_hasher.verify(
            user.password_hash if user else dummy_password_hash, payload.password
        )
    except VerifyMismatchError:
        raise _unauthorized("Invalid email or password") from None
    if user is None:
        raise _unauthorized("Invalid email or password")
    if password_hasher.check_needs_rehash(user.password_hash):
        user.password_hash = password_hasher.hash(payload.password)
    return _new_session(db, user, response)


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(db: DbSession, auth: ActiveSession) -> Response:
    db.delete(auth)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers={"Cache-Control": "no-store"})


@router.get("/profile")
def read_profile(response: Response, user: CurrentUser) -> ProfileResponse:
    response.headers["Cache-Control"] = "no-store"
    return ProfileResponse.model_validate(user)


@router.put("/profile")
def update_profile(
    payload: ProfileUpdate,
    response: Response,
    db: DbSession,
    user: CurrentUser,
) -> ProfileResponse:
    lock_user(db, user.id)
    db.refresh(user)
    changes = {
        field: value
        for field, value in payload.model_dump().items()
        if getattr(user, field) != value
    }
    for field, value in changes.items():
        setattr(user, field, value)
    if changes:
        user.profile_revision += 1
    result = ProfileResponse.model_validate(user)
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return result
