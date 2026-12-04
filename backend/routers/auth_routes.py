"""Authentication and user session routes."""

import logging
from dataclasses import dataclass
from typing import Optional, List
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.database.db import get_db
from backend.database.models import User, Organization, AuditLog
from backend.core.auth_manager import (
    AuthManager,
    IMPERSONATION_COOKIE_NAME,
    IMPERSONATION_TTL_SECONDS,
)
from backend.core.security_guard import security_guard

logger = logging.getLogger("cloudhub.api.auth")
router = APIRouter(prefix="/api/hub/auth", tags=["auth"])

bearer_scheme = HTTPBearer(auto_error=False)


@dataclass
class SessionContext:
    """Resolved real and effective user context for an authenticated HTTP request."""

    real_user: User
    effective_user: User
    is_impersonating: bool
    audit_username: str


def get_client_ip(request: Request) -> str:
    """Extract real client IP respecting proxy headers."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "0.0.0.0"


def get_audit_username(request: Optional[Request], fallback_user: Optional[User] = None) -> str:
    """Return attribution username including impersonation actor when active."""
    if request is not None:
        audit_name = getattr(getattr(request, "state", None), "audit_username", None)
        if audit_name:
            return str(audit_name)
    if fallback_user is not None and getattr(fallback_user, "username", None):
        return str(fallback_user.username)
    return "unknown"


def get_real_user(
    request: Request,
    auth_header: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Extract and validate the real authenticated user strictly from ch_session / Bearer token."""
    token = None
    if auth_header and auth_header.credentials:
        token = auth_header.credentials
    elif "ch_session" in request.cookies:
        token = request.cookies.get("ch_session")

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    def lookup_user(uid: int) -> Optional[User]:
        return db.query(User).filter(User.id == uid).first()

    user = AuthManager.validate_session(token, lookup_user)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return user


def resolve_session_context(
    request: Request,
    auth_header: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> SessionContext:
    """Resolve authenticated actor and optional valid impersonation target from ch_impersonate."""
    real_user = get_real_user(request=request, auth_header=auth_header, db=db)

    def lookup_user(uid: int) -> Optional[User]:
        return db.query(User).filter(User.id == uid).first()

    imp_token = request.cookies.get(IMPERSONATION_COOKIE_NAME)
    target_user = (
        AuthManager.validate_impersonation_token(imp_token, real_user, lookup_user)
        if imp_token
        else None
    )

    is_impersonating = target_user is not None
    effective_user = target_user if target_user is not None else real_user
    audit_username = (
        AuthManager.format_impersonated_username(real_user.username, effective_user.username)
        if is_impersonating
        else real_user.username
    )

    request.state.real_user = real_user
    request.state.effective_user = effective_user
    request.state.is_impersonating = is_impersonating
    request.state.audit_username = audit_username

    return SessionContext(
        real_user=real_user,
        effective_user=effective_user,
        is_impersonating=is_impersonating,
        audit_username=audit_username,
    )


def get_current_user(
    ctx: SessionContext = Depends(resolve_session_context),
) -> User:
    """Return effective user (impersonated target when active, otherwise real authenticated user)."""
    return ctx.effective_user


def require_roles(allowed_roles: List[str]):
    """Role-based authorization guard dependency factory."""
    def role_checker(user: User = Depends(get_current_user)) -> User:
        if user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Operation requires one of roles: {allowed_roles}",
            )
        return user
    return role_checker


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1)
    password: str = Field(..., min_length=1)


class LoginResponse(BaseModel):
    token: str
    user: dict


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str = Field(..., min_length=6)


class UpdateOwnerProfileRequest(BaseModel):
    current_password: str = Field(..., min_length=1)
    new_username: Optional[str] = Field(None, min_length=1, max_length=50)
    new_password: Optional[str] = Field(None, min_length=6)


class ImpersonateRequest(BaseModel):
    user_id: Optional[int] = None


@router.post("/login", response_model=LoginResponse)
def login(
    req: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    ip = get_client_ip(request)
    is_locked, remaining = security_guard.is_locked(ip, req.username)
    if is_locked:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Account or IP locked due to too many failed attempts. Try again in {remaining} seconds.",
        )

    user = db.query(User).filter(User.username == req.username.strip()).first()
    if not user:
        # Non-existent user: track rate-limit/lockout on IP without polluting the audit log with brute-force scans
        locked_now, rem = security_guard.record_failure(ip, req.username)
        logger.warning(
            "[security] Failed CloudHub login attempt for non-existent user '%s' from %s (locked=%s)",
            req.username,
            ip,
            locked_now,
        )
        if locked_now:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Account or IP locked. Try again in {rem} seconds.",
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )

    if not AuthManager.verify_password(req.password, user.password_hash):
        locked_now, rem = security_guard.record_failure(ip, user.username)
        logger.warning(
            "[security] Failed password attempt for valid user '%s' from %s (locked=%s)",
            user.username,
            ip,
            locked_now,
        )
        # Record failed audit log attributed to the user's tenant organization
        log = AuditLog(
            username=user.username,
            org_id=user.org_id,
            action="LOGIN_FAILED",
            target_type="auth",
            ip_address=ip,
            details=f"Failed password attempt for user '{user.username}' (locked={locked_now})",
        )
        db.add(log)
        db.commit()

        if locked_now:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Account locked. Try again in {rem} seconds.",
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )

    security_guard.record_success(ip, req.username)

    token = AuthManager.create_session(user.id, user.password_hash)

    # Set secure HttpOnly cookie and clear any leftover impersonation cookie
    response.delete_cookie(IMPERSONATION_COOKIE_NAME)
    response.set_cookie(
        key="ch_session",
        value=token,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
        max_age=604800,  # 7 days
    )

    # Audit log
    db.add(
        AuditLog(
            username=user.username,
            org_id=user.org_id,
            action="LOGIN_SUCCESS",
            target_type="auth",
            ip_address=ip,
        )
    )
    db.commit()

    org_name = user.organization.name if user.organization else None
    org_icon = user.organization.icon_data if user.organization else None

    return {
        "token": token,
        "user": {
            "id": user.id,
            "username": user.username,
            "email": user.email,
            "role": user.role,
            "org_id": user.org_id,
            "org_name": org_name,
            "org_icon": org_icon,
        },
    }


@router.post("/logout")
async def logout(response: Response, user: User = Depends(get_real_user)):
    from backend.core.tunnel_server import tunnel_server
    await tunnel_server.close_user_websockets(user.id)
    response.delete_cookie("ch_session")
    response.delete_cookie(IMPERSONATION_COOKIE_NAME)
    return {"status": "ok", "message": "Logged out successfully"}


@router.get("/me")
def get_me(ctx: SessionContext = Depends(resolve_session_context)):
    user = ctx.effective_user
    group_ids = [p.group_id for p in user.group_permissions]
    org_name = user.organization.name if user.organization else None
    org_icon = user.organization.icon_data if user.organization else None
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "role": user.role,
        "org_id": user.org_id,
        "org_name": org_name,
        "org_icon": org_icon,
        "group_ids": group_ids,
        "created_at": user.created_at.isoformat() if user.created_at else None,
        "impersonation": {
            "active": ctx.is_impersonating,
            "actor": {
                "id": ctx.real_user.id,
                "username": ctx.real_user.username,
                "role": ctx.real_user.role,
                "org_id": ctx.real_user.org_id,
            }
            if ctx.is_impersonating
            else None,
        },
    }


@router.get("/impersonate/candidates")
def list_impersonation_candidates(
    org_id: Optional[int] = Query(None),
    real_user: User = Depends(get_real_user),
    db: Session = Depends(get_db),
):
    """List hierarchically subordinate accounts the authenticated admin can impersonate."""
    if real_user.role not in ("superadmin", "org_admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can inspect impersonation candidates",
        )

    query = db.query(User).filter(User.id != real_user.id)
    if real_user.role == "superadmin":
        query = query.filter(User.role.in_(["org_admin", "group_operator"]))
        if org_id is not None:
            query = query.filter(User.org_id == org_id)
    else:
        if not real_user.org_id:
            return []
        query = query.filter(
            User.org_id == real_user.org_id,
            User.role == "group_operator",
        )

    org_map = {o.id: o.name for o in db.query(Organization.id, Organization.name).all()}
    users = query.all()
    candidates = [
        {
            "id": u.id,
            "username": u.username,
            "role": u.role,
            "org_id": u.org_id,
            "org_name": org_map.get(u.org_id, f"Tenant #{u.org_id}") if u.org_id else "Platform",
        }
        for u in users
    ]
    candidates.sort(key=lambda c: ((c["org_name"] or "").lower(), 0 if c["role"] == "org_admin" else 1, c["username"].lower()))
    return candidates


@router.post("/impersonate")
async def set_impersonation(
    req: ImpersonateRequest,
    request: Request,
    response: Response,
    real_user: User = Depends(get_real_user),
    db: Session = Depends(get_db),
):
    """Start, switch, or exit subordinate user impersonation via secondary ch_impersonate cookie."""
    from backend.core.tunnel_server import tunnel_server

    def lookup_user(uid: int) -> Optional[User]:
        return db.query(User).filter(User.id == uid).first()

    prev_token = request.cookies.get(IMPERSONATION_COOKIE_NAME)
    prev_target = (
        AuthManager.validate_impersonation_token(prev_token, real_user, lookup_user)
        if prev_token
        else None
    )

    client_ip = get_client_ip(request)

    if req.user_id is None:
        response.delete_cookie(IMPERSONATION_COOKIE_NAME)
        await tunnel_server.close_user_websockets(real_user.id)
        if prev_target is not None:
            db.add(
                AuditLog(
                    username=real_user.username,
                    org_id=prev_target.org_id,
                    action="IMPERSONATION_STOP",
                    target_type="user",
                    target_id=str(prev_target.id),
                    ip_address=client_ip,
                    details=f"Administrator '{real_user.username}' stopped impersonating '{prev_target.username}' ({prev_target.role})",
                )
            )
            db.commit()
        return {"status": "ok", "impersonating": False}

    target = lookup_user(req.user_id)
    if not target:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Target user not found",
        )

    if not AuthManager.can_impersonate(real_user, target):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient hierarchy privileges to impersonate this account",
        )

    imp_token = AuthManager.create_impersonation_token(real_user, target)
    response.set_cookie(
        key=IMPERSONATION_COOKIE_NAME,
        value=imp_token,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
        max_age=IMPERSONATION_TTL_SECONDS,
    )
    await tunnel_server.close_user_websockets(real_user.id)

    db.add(
        AuditLog(
            username=real_user.username,
            org_id=target.org_id,
            action="IMPERSONATION_START",
            target_type="user",
            target_id=str(target.id),
            ip_address=client_ip,
            details=f"Administrator '{real_user.username}' started impersonating '{target.username}' ({target.role})",
        )
    )
    db.commit()

    return {
        "status": "ok",
        "impersonating": True,
        "target": {
            "id": target.id,
            "username": target.username,
            "role": target.role,
            "org_id": target.org_id,
        },
    }


@router.post("/change-password")
def change_password(
    req: ChangePasswordRequest,
    request: Request,
    response: Response,
    ctx: SessionContext = Depends(resolve_session_context),
    db: Session = Depends(get_db),
):
    if ctx.is_impersonating:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot modify account credentials while impersonating another user",
        )
    user = ctx.effective_user
    if not AuthManager.verify_password(req.old_password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Incorrect current password",
        )

    user.password_hash = AuthManager.hash_password(req.new_password)
    db.commit()

    # Issuing new session token and refreshing HttpOnly cookie since old one was invalidated
    new_token = AuthManager.create_session(user.id, user.password_hash)
    response.set_cookie(
        key="ch_session",
        value=new_token,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
        max_age=604800,
    )

    db.add(
        AuditLog(
            username=user.username,
            org_id=user.org_id,
            action="CHANGE_OWN_PASSWORD",
            target_type="auth",
            target_id=str(user.id),
            ip_address=get_client_ip(request),
            details=f"User '{user.username}' changed their own password",
        )
    )
    db.commit()

    return {
        "status": "ok",
        "message": "Password changed successfully. All previous sessions invalidated.",
        "token": new_token,
    }


@router.put("/owner-profile")
def update_owner_profile(
    req: UpdateOwnerProfileRequest,
    request: Request,
    response: Response,
    ctx: SessionContext = Depends(resolve_session_context),
    db: Session = Depends(get_db),
):
    """Allows the platform owner (superadmin) to update their username and/or password with current password confirmation."""
    if ctx.is_impersonating:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot modify account credentials while impersonating another user",
        )
    user = ctx.effective_user
    if user.role != "superadmin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only superadmin owner can update credentials via this endpoint",
        )

    if not AuthManager.verify_password(req.current_password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Incorrect current password",
        )

    changes = []
    old_username = user.username

    if req.new_username and req.new_username.strip() and req.new_username.strip() != user.username:
        clean_name = req.new_username.strip()
        existing = db.query(User).filter(User.username == clean_name, User.id != user.id).first()
        if existing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Username '{clean_name}' is already taken",
            )
        user.username = clean_name
        changes.append(f"username updated to '{clean_name}'")

    if req.new_password and req.new_password.strip():
        user.password_hash = AuthManager.hash_password(req.new_password.strip())
        changes.append("password updated")

    if not changes:
        return {
            "status": "ok",
            "message": "No changes requested",
            "user": {
                "id": user.id,
                "username": user.username,
                "role": user.role,
                "org_id": user.org_id,
            },
        }

    db.commit()

    new_token = AuthManager.create_session(user.id, user.password_hash)
    response.set_cookie(
        key="ch_session",
        value=new_token,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
        max_age=604800,
    )

    db.add(
        AuditLog(
            username=user.username,
            action="UPDATE_OWNER_PROFILE",
            target_type="auth",
            ip_address=get_client_ip(request),
            details=f"Owner profile updated from '{old_username}': {', '.join(changes)}",
        )
    )
    db.commit()

    return {
        "status": "ok",
        "message": f"Owner profile updated successfully ({', '.join(changes)})",
        "token": new_token,
        "user": {
            "id": user.id,
            "username": user.username,
            "role": user.role,
            "org_id": user.org_id,
        },
    }
