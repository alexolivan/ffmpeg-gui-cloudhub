"""Multi-tenant management routes for Organizations, Groups, Users, Nodes and Tokens."""

import re
import secrets
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional, List, Any
from urllib.parse import quote
from fastapi import APIRouter, Depends, HTTPException, status, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.database.db import get_db, ensure_default_team_for_org
from backend.database.models import (
    User,
    Organization,
    NodeGroup,
    UserGroupPermission,
    EnrollmentToken,
    EnrolledNode,
    AuditLog,
    SystemSettings,
    Team,
    TeamMember,
)
from backend.core.auth_manager import AuthManager
from backend.core.telemetry_collector import telemetry_collector
from backend.routers.auth_routes import get_current_user, require_roles, get_client_ip, get_audit_username
from backend.services.email_service import normalize_email, send_user_access_email

logger = logging.getLogger("cloudhub.api.tenants")
router = APIRouter(prefix="/api/hub", tags=["tenants"])


# =========================================================================
# Pydantic Schemas
# =========================================================================

class CreateOrgRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=150)
    slug: str = Field(..., min_length=2, max_length=100)
    icon_data: Optional[str] = None
    admin_username: Optional[str] = None
    admin_password: str = Field(..., min_length=6)
    admin_email: Optional[str] = None
    send_welcome_email: bool = False
    lang: str = "en"


class UpdateOrgRequest(BaseModel):
    name: Optional[str] = None
    slug: Optional[str] = Field(None, min_length=2, max_length=100)
    icon_data: Optional[str] = None


class CreateGroupRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=150)
    icon_data: Optional[str] = None


class UpdateGroupRequest(BaseModel):
    name: Optional[str] = None
    icon_data: Optional[str] = None
    org_id: Optional[int] = None


class CreateUserRequest(BaseModel):
    username: str = Field(..., min_length=2, max_length=100)
    password: str = Field(..., min_length=6)
    role: str = Field("group_operator", pattern="^(org_admin|group_operator)$")
    email: Optional[str] = None
    group_ids: Optional[List[int]] = None
    team_ids: Optional[List[int]] = None
    all_groups_access: bool = False
    include_ungrouped: bool = False
    send_welcome_email: bool = False
    mail_source: Optional[str] = None
    lang: str = "en"


class CreateUserGlobalRequest(BaseModel):
    username: str = Field(..., min_length=2, max_length=100)
    password: str = Field(..., min_length=6)
    role: str = Field("group_operator", pattern="^(org_admin|group_operator)$")
    org_id: Optional[int] = None
    email: Optional[str] = None
    group_ids: Optional[List[int]] = None
    team_ids: Optional[List[int]] = None
    all_groups_access: bool = False
    include_ungrouped: bool = False
    send_welcome_email: bool = False
    mail_source: Optional[str] = None
    lang: str = "en"


class UpdateUserRequest(BaseModel):
    username: Optional[str] = Field(None, min_length=2, max_length=100)
    password: Optional[str] = Field(None, min_length=6)
    role: Optional[str] = Field(None, pattern="^(org_admin|group_operator)$")
    email: Optional[str] = None
    org_id: Optional[int] = None
    group_ids: Optional[List[int]] = None
    all_groups_access: Optional[bool] = None
    include_ungrouped: Optional[bool] = None
    send_notification_email: bool = False
    mail_source: Optional[str] = None
    lang: str = "en"


class SendUserAccessEmailRequest(BaseModel):
    mail_source: Optional[str] = None
    lang: str = "en"


class CreateTokenRequest(BaseModel):
    org_id: int
    group_id: Optional[int] = None
    validity_hours: int = Field(24, ge=1, le=720)


class UpdateNodeRequest(BaseModel):
    name: Optional[str] = None
    group_id: Optional[int] = None
    org_id: Optional[int] = None
    icon_data: Optional[str] = None


class LcdLocatorRequest(BaseModel):
    active: bool


# =========================================================================
# Organizations Endpoints
# =========================================================================

@router.get("/orgs")
def list_organizations(
    user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    if user.role == "superadmin":
        orgs = db.query(Organization).order_by(Organization.name).all()
    else:
        orgs = db.query(Organization).filter(Organization.id == user.org_id).all()

    # Load platform branding fallback for the Default tenant
    plat_url_rec = db.query(SystemSettings).filter(SystemSettings.key == "login_logo_url").first()
    plat_text_rec = db.query(SystemSettings).filter(SystemSettings.key == "login_logo_text").first()
    plat_logo = plat_url_rec.value.strip('"') if plat_url_rec and plat_url_rec.value else None
    plat_text = plat_text_rec.value.strip('"') if plat_text_rec and plat_text_rec.value else "CH"

    result = []
    for o in orgs:
        icon_display = o.icon_data
        if not icon_display and o.slug == "default":
            icon_display = plat_logo or plat_text

        result.append(
            {
                "id": o.id,
                "name": o.name,
                "slug": o.slug,
                "icon_data": icon_display,
                "groups_count": len(o.groups),
                "nodes_count": len(o.nodes),
                "users_count": len(o.users),
                "created_at": o.created_at.isoformat() if o.created_at else None,
            }
        )
    return result


@router.post("/orgs")
def create_organization(
    req: CreateOrgRequest,
    request: Request,
    user: User = Depends(require_roles(["superadmin"])),
    db: Session = Depends(get_db),
):
    slug_clean = req.slug.strip().lower()
    existing_org = db.query(Organization).filter(Organization.slug == slug_clean).first()
    if existing_org:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Organization with slug '{slug_clean}' already exists",
        )

    admin_username = req.admin_username.strip() if req.admin_username else f"admin_{slug_clean}"
    existing_user = db.query(User).filter(User.username == admin_username).first()
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"User with username '{admin_username}' already exists",
        )

    try:
        clean_admin_email = normalize_email(req.admin_email)
    except ValueError as err:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(err))

    # Atomic creation of Organization and its initial org_admin
    org = Organization(
        name=req.name.strip(),
        slug=slug_clean,
        icon_data=req.icon_data,
    )
    db.add(org)
    db.flush()

    org_admin = User(
        username=admin_username,
        email=clean_admin_email,
        password_hash=AuthManager.hash_password(req.admin_password),
        role="org_admin",
        org_id=org.id,
    )
    db.add(org_admin)
    ensure_default_team_for_org(db, org.id)

    audit_actor = get_audit_username(request, user)
    db.add(
        AuditLog(
            username=audit_actor,
            org_id=org.id,
            action="CREATE_ORGANIZATION",
            target_type="organization",
            target_id=str(org.id),
            details=f"Created org '{org.name}' with admin '{admin_username}'",
        )
    )
    db.commit()

    email_notification = None
    if req.send_welcome_email:
        if not org_admin.email:
            email_notification = {
                "requested": True,
                "sent": False,
                "source": None,
                "recipient": None,
                "error": "Admin email address is not configured.",
            }
        else:
            email_notification = send_user_access_email(
                db=db,
                actor=user,
                request=request,
                target_user=org_admin,
                org_name=org.name,
                event_type="welcome",
                plain_password=req.admin_password,
                mail_source="owner",
                lang=req.lang,
            )
            db.add(
                AuditLog(
                    username=audit_actor,
                    org_id=org.id,
                    action="EMAIL_SENT" if email_notification.get("sent") else "EMAIL_FAILED",
                    target_type="email",
                    target_id=str(org_admin.id),
                    ip_address=get_client_ip(request),
                    details=(
                        f"Welcome email for new tenant admin '{org_admin.username}' to '{org_admin.email}' "
                        f"via source={email_notification.get('source') or 'owner'}: "
                        f"{'sent' if email_notification.get('sent') else email_notification.get('error')}"
                    ),
                )
            )
            db.commit()

    return {
        "status": "ok",
        "organization": {
            "id": org.id,
            "name": org.name,
            "slug": org.slug,
            "icon_data": org.icon_data,
        },
        "admin_user": {
            "id": org_admin.id,
            "username": org_admin.username,
            "email": org_admin.email,
            "role": org_admin.role,
        },
        "email_notification": email_notification,
    }


@router.put("/orgs/{org_id}")
def update_organization(
    org_id: int,
    req: UpdateOrgRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user.role != "superadmin" and (user.role != "org_admin" or user.org_id != org_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    org = db.query(Organization).filter(Organization.id == org_id).first()
    if not org:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")

    if req.name is not None:
        org.name = req.name.strip()
    if req.icon_data is not None:
        org.icon_data = req.icon_data

    if req.slug is not None:
        new_slug = re.sub(r"[\s_]+", "-", re.sub(r"[^\w\s-]", "", req.slug.strip().lower())).strip("-")
        if len(new_slug) < 2:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Slug must be at least 2 characters",
            )
        if new_slug != org.slug:
            if user.role != "superadmin":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Only superadmin can modify tenant slug/seed",
                )
            if org.slug == "default":
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Cannot modify the default organization slug",
                )

            # Check uniqueness against other organizations
            existing_org = (
                db.query(Organization)
                .filter(Organization.slug == new_slug, Organization.id != org_id)
                .first()
            )
            if existing_org:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Tenant slug '{new_slug}' is already in use by another organization",
                )

            old_slug = org.slug
            # Calculate cascade updates for all users in this tenant
            tenant_users = db.query(User).filter(User.org_id == org_id).all()
            user_renames = []
            for u in tenant_users:
                new_uname = None
                if u.username == f"admin_{old_slug}":
                    new_uname = f"admin_{new_slug}"
                elif u.username.startswith(f"{old_slug}_"):
                    suffix = u.username[len(old_slug) + 1 :]
                    new_uname = f"{new_slug}_{suffix}"

                if new_uname and new_uname != u.username:
                    user_renames.append((u, new_uname))

            # Validate that none of the new usernames collide with existing users outside this set
            for u, new_uname in user_renames:
                collision = (
                    db.query(User)
                    .filter(User.username == new_uname, User.id != u.id)
                    .first()
                )
                if collision:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Cannot cascade rename user '{u.username}' to '{new_uname}': username already taken by another account",
                    )

            # Apply user renames
            audit_actor = get_audit_username(request, user)
            for u, new_uname in user_renames:
                old_uname = u.username
                u.username = new_uname
                db.add(
                    AuditLog(
                        username=audit_actor,
                        org_id=org.id,
                        action="UPDATE_USER",
                        target_type="user",
                        target_id=str(u.id),
                        details=f"Cascaded rename from '{old_uname}' to '{new_uname}' due to tenant slug change ('{old_slug}' -> '{new_slug}')",
                    )
                )

            org.slug = new_slug
            db.add(
                AuditLog(
                    username=audit_actor,
                    org_id=org.id,
                    action="UPDATE_ORGANIZATION",
                    target_type="organization",
                    target_id=str(org.id),
                    details=f"Updated tenant slug/seed from '{old_slug}' to '{new_slug}' (cascaded {len(user_renames)} user logins)",
                )
            )

    db.commit()
    return {"status": "ok", "organization": {"id": org.id, "name": org.name, "slug": org.slug, "icon_data": org.icon_data}}


@router.delete("/orgs/{org_id}")
def delete_organization(
    org_id: int,
    user: User = Depends(require_roles(["superadmin"])),
    db: Session = Depends(get_db),
):
    org = db.query(Organization).filter(Organization.id == org_id).first()
    if not org:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")

    db.delete(org)
    db.add(
        AuditLog(
            username=user.username,
            action="DELETE_ORGANIZATION",
            target_type="organization",
            target_id=str(org_id),
            details=f"Deleted org '{org.name}' and all associated nodes/users",
        )
    )
    db.commit()
    return {"status": "ok", "message": f"Organization {org_id} deleted"}


# =========================================================================
# Node Groups Endpoints
# =========================================================================

@router.get("/groups")
def list_all_groups(
    org_id: Optional[int] = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """List groups across accessible tenants, with optional tenant filtering and org_name resolution."""
    query = db.query(NodeGroup)
    if user.role != "superadmin":
        query = query.filter(NodeGroup.org_id == user.org_id)
        if user.role == "group_operator":
            allowed_group_ids = [p.group_id for p in user.group_permissions]
            query = query.filter(NodeGroup.id.in_(allowed_group_ids))
    elif org_id is not None:
        query = query.filter(NodeGroup.org_id == org_id)

    groups = query.order_by(NodeGroup.name).all()
    org_map = {o.id: o.name for o in db.query(Organization.id, Organization.name).all()}
    return [
        {
            "id": g.id,
            "org_id": g.org_id,
            "org_name": org_map.get(g.org_id, f"Tenant #{g.org_id}"),
            "name": g.name,
            "icon_data": g.icon_data,
            "nodes_count": len(g.nodes),
            "created_at": g.created_at.isoformat() if g.created_at else None,
        }
        for g in groups
    ]


@router.get("/orgs/{org_id}/groups")
def list_groups(
    org_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user.role != "superadmin" and user.org_id != org_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    query = db.query(NodeGroup).filter(NodeGroup.org_id == org_id)
    if user.role == "group_operator":
        allowed_group_ids = [p.group_id for p in user.group_permissions]
        query = query.filter(NodeGroup.id.in_(allowed_group_ids))

    groups = query.order_by(NodeGroup.name).all()
    org_obj = db.query(Organization).filter(Organization.id == org_id).first()
    org_name = org_obj.name if org_obj else f"Tenant #{org_id}"
    return [
        {
            "id": g.id,
            "org_id": g.org_id,
            "org_name": org_name,
            "name": g.name,
            "icon_data": g.icon_data,
            "nodes_count": len(g.nodes),
            "created_at": g.created_at.isoformat() if g.created_at else None,
        }
        for g in groups
    ]


@router.post("/orgs/{org_id}/groups")
def create_group(
    org_id: int,
    req: CreateGroupRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user.role != "superadmin" and (user.role != "org_admin" or user.org_id != org_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    clean_name = req.name.strip()
    if not clean_name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Group name is required")

    existing = db.query(NodeGroup).filter(
        NodeGroup.org_id == org_id,
        NodeGroup.name == clean_name
    ).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"A group named '{clean_name}' already exists in this tenant",
        )

    group = NodeGroup(org_id=org_id, name=clean_name, icon_data=req.icon_data)
    db.add(group)
    db.commit()
    return {"status": "ok", "group": {"id": group.id, "name": group.name, "org_id": group.org_id}}


@router.put("/groups/{group_id}")
def update_group(
    group_id: int,
    req: UpdateGroupRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    group = db.query(NodeGroup).filter(NodeGroup.id == group_id).first()
    if not group:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Group not found")

    if user.role != "superadmin" and (user.role != "org_admin" or user.org_id != group.org_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    target_org_id = req.org_id if (req.org_id is not None and user.role == "superadmin") else group.org_id
    clean_name = req.name.strip() if req.name is not None else group.name

    if not clean_name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Group name cannot be empty")

    # Check for name collision in target org
    existing = db.query(NodeGroup).filter(
        NodeGroup.org_id == target_org_id,
        NodeGroup.name == clean_name,
        NodeGroup.id != group_id,
    ).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"A group named '{clean_name}' already exists in this tenant",
        )

    if req.name is not None:
        group.name = clean_name
    if req.icon_data is not None:
        group.icon_data = req.icon_data
    if req.org_id is not None and user.role == "superadmin":
        group.org_id = req.org_id

    db.commit()
    return {"status": "ok", "group": {"id": group.id, "name": group.name}}


@router.put("/orgs/{org_id}/groups/{group_id}")
def update_group_with_org(
    org_id: int,
    group_id: int,
    req: UpdateGroupRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return update_group(group_id=group_id, req=req, user=user, db=db)


@router.delete("/orgs/{org_id}/groups/{group_id}")
def delete_group_with_org(
    org_id: int,
    group_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return delete_group(group_id=group_id, user=user, db=db)


@router.delete("/groups/{group_id}")
def delete_group(
    group_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    group = db.query(NodeGroup).filter(NodeGroup.id == group_id).first()
    if not group:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Group not found")

    if user.role != "superadmin" and (user.role != "org_admin" or user.org_id != group.org_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    # Set group_id = None for associated nodes
    for node in group.nodes:
        node.group_id = None

    db.delete(group)
    db.commit()
    return {"status": "ok", "message": f"Group {group_id} deleted"}


# =========================================================================
# Users and Group Permissions Endpoints
# =========================================================================

@router.get("/users")
def list_all_users(
    org_id: Optional[int] = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(User)
    if user.role != "superadmin":
        query = query.filter(User.org_id == user.org_id)
    elif org_id is not None:
        query = query.filter(User.org_id == org_id)

    users = query.all()
    org_map = {o.id: o.name for o in db.query(Organization.id, Organization.name).all()}
    group_map = {g.id: g.name for g in db.query(NodeGroup.id, NodeGroup.name).all()}

    return [
        {
            "id": u.id,
            "username": u.username,
            "email": u.email,
            "role": u.role,
            "org_id": u.org_id,
            "org_name": org_map.get(u.org_id, "Platform / Superadmin") if u.org_id else "Platform / Superadmin",
            "group_ids": [p.group_id for p in u.group_permissions],
            "group_names": [group_map.get(p.group_id, f"Group #{p.group_id}") for p in u.group_permissions if p.group_id in group_map],
            "groups": [{"id": p.group_id, "name": group_map.get(p.group_id, f"Group #{p.group_id}")} for p in u.group_permissions if p.group_id in group_map],
            "all_groups_access": bool(getattr(u, "all_groups_access", False)),
            "include_ungrouped": bool(getattr(u, "include_ungrouped", False)),
            "created_at": u.created_at.isoformat() if u.created_at else None,
        }
        for u in users
    ]


@router.post("/users")
def create_user_global(
    req: CreateUserGlobalRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if current_user.role == "superadmin":
        target_org_id = req.org_id
        if not target_org_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Organization ID is required to create a tenant user",
            )
    else:
        target_org_id = current_user.org_id

    org = db.query(Organization).filter(Organization.id == target_org_id).first()
    if not org:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Organization #{target_org_id} not found",
        )

    if org.slug == "default":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Users cannot be assigned to the virtual Default tenant. Please select a user-created tenant organization.",
        )

    return create_user(
        org_id=target_org_id,
        req=CreateUserRequest(
            username=req.username,
            password=req.password,
            role=req.role,
            email=req.email,
            group_ids=req.group_ids,
            team_ids=req.team_ids,
            all_groups_access=req.all_groups_access,
            include_ungrouped=req.include_ungrouped,
            send_welcome_email=req.send_welcome_email,
            mail_source=req.mail_source,
            lang=req.lang,
        ),
        request=request,
        current_user=current_user,
        db=db,
    )


@router.get("/orgs/{org_id}/users")
def list_users(
    org_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user.role != "superadmin" and (user.role != "org_admin" or user.org_id != org_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    users = db.query(User).filter(User.org_id == org_id).all()
    org_obj = db.query(Organization).filter(Organization.id == org_id).first()
    org_name = org_obj.name if org_obj else f"Tenant #{org_id}"
    group_map = {g.id: g.name for g in db.query(NodeGroup.id, NodeGroup.name).filter(NodeGroup.org_id == org_id).all()}

    return [
        {
            "id": u.id,
            "username": u.username,
            "email": u.email,
            "role": u.role,
            "org_id": u.org_id,
            "org_name": org_name,
            "group_ids": [p.group_id for p in u.group_permissions],
            "group_names": [group_map.get(p.group_id, f"Group #{p.group_id}") for p in u.group_permissions if p.group_id in group_map],
            "groups": [{"id": p.group_id, "name": group_map.get(p.group_id, f"Group #{p.group_id}")} for p in u.group_permissions if p.group_id in group_map],
            "all_groups_access": bool(getattr(u, "all_groups_access", False)),
            "include_ungrouped": bool(getattr(u, "include_ungrouped", False)),
            "created_at": u.created_at.isoformat() if u.created_at else None,
        }
        for u in users
    ]


@router.post("/orgs/{org_id}/users")
def create_user(
    org_id: int,
    req: CreateUserRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if current_user.role != "superadmin" and (
        current_user.role != "org_admin" or current_user.org_id != org_id
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    if current_user.role != "superadmin" and (req.mail_source or "").strip().lower() == "owner":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tenants are not permitted to send emails via the Platform Owner SMTP server.",
        )

    org_rec = db.query(Organization).filter(Organization.id == org_id).first()
    if org_rec and org_rec.slug == "default":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Users cannot be assigned to the virtual Default tenant. Please select a user-created tenant organization.",
        )

    try:
        clean_email = normalize_email(req.email)
    except ValueError as err:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(err))

    username_clean = req.username.strip()
    existing = db.query(User).filter(User.username == username_clean).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Username '{username_clean}' already taken",
        )

    is_operator = req.role == "group_operator"
    all_groups_flag = bool(req.all_groups_access) if is_operator else False
    include_ungrouped_flag = bool(req.include_ungrouped) if (is_operator and not all_groups_flag) else False

    new_user = User(
        username=username_clean,
        email=clean_email,
        password_hash=AuthManager.hash_password(req.password),
        role=req.role,
        org_id=org_id,
        all_groups_access=all_groups_flag,
        include_ungrouped=include_ungrouped_flag,
    )
    db.add(new_user)
    db.flush()

    if is_operator and not all_groups_flag and req.group_ids:
        for gid in req.group_ids:
            # Verify group belongs to this org
            g = db.query(NodeGroup).filter(NodeGroup.id == gid, NodeGroup.org_id == org_id).first()
            if g:
                db.add(UserGroupPermission(user_id=new_user.id, group_id=gid))

    if req.role == "group_operator":
        assigned_team = False
        if req.team_ids:
            for tid in req.team_ids:
                tm = db.query(Team).filter(Team.id == tid, Team.org_id == org_id).first()
                if tm:
                    db.add(TeamMember(team_id=tm.id, user_id=new_user.id))
                    assigned_team = True
        if not assigned_team:
            ensure_default_team_for_org(db, org_id)

    db.commit()

    email_notification = None
    if req.send_welcome_email:
        if not new_user.email:
            email_notification = {
                "requested": True,
                "sent": False,
                "source": None,
                "recipient": None,
                "error": "User has no email address configured.",
            }
        else:
            try:
                email_notification = send_user_access_email(
                    db=db,
                    actor=current_user,
                    request=request,
                    target_user=new_user,
                    org_name=org_rec.name if org_rec else None,
                    event_type="welcome",
                    plain_password=req.password,
                    mail_source=req.mail_source,
                    lang=req.lang,
                )
            except PermissionError as exc:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))

            db.add(
                AuditLog(
                    username=get_audit_username(request, current_user),
                    org_id=org_id,
                    action="EMAIL_SENT" if email_notification.get("sent") else "EMAIL_FAILED",
                    target_type="email",
                    target_id=str(new_user.id),
                    ip_address=get_client_ip(request),
                    details=(
                        f"Welcome email for '{new_user.username}' to '{new_user.email}' "
                        f"(source={email_notification.get('source') or 'none'}): "
                        f"{'sent' if email_notification.get('sent') else email_notification.get('error')}"
                    ),
                )
            )
            db.commit()

    return {
        "status": "ok",
        "user": {
            "id": new_user.id,
            "username": new_user.username,
            "email": new_user.email,
            "role": new_user.role,
        },
        "email_notification": email_notification,
    }


@router.patch("/users/{user_id}")
@router.put("/users/{user_id}")
def update_user(
    user_id: int,
    req: UpdateUserRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    target_user = db.query(User).filter(User.id == user_id).first()
    if not target_user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    if current_user.role != "superadmin" and (
        current_user.role != "org_admin" or current_user.org_id != target_user.org_id
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    if current_user.role != "superadmin":
        if target_user.role != "group_operator":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only superadmin can modify or reset a Tenant Administrator",
            )
        if req.role is not None and req.role != "group_operator":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only superadmin can assign Tenant Administrator role",
            )

    if current_user.role != "superadmin" and (req.mail_source or "").strip().lower() == "owner":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tenants are not permitted to send emails via the Platform Owner SMTP server.",
        )

    prev_role = target_user.role
    prev_org_id = target_user.org_id
    changes_summary = []

    if req.email is not None:
        try:
            clean_email = normalize_email(req.email)
        except ValueError as err:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(err))
        if clean_email != target_user.email:
            target_user.email = clean_email
            changes_summary.append(
                f"Email updated to {clean_email}" if clean_email else "Email removed"
            )

    audit_actor = get_audit_username(request, current_user)
    if req.username:
        new_username = req.username.strip()
        if new_username != target_user.username:
            existing = (
                db.query(User)
                .filter(User.username == new_username, User.id != user_id)
                .first()
            )
            if existing:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"User with username '{new_username}' already exists",
                )
            old_username = target_user.username
            target_user.username = new_username
            changes_summary.append(f"Username updated to {new_username}")
            db.add(
                AuditLog(
                    username=audit_actor,
                    org_id=target_user.org_id,
                    action="UPDATE_USER",
                    target_type="user",
                    target_id=str(target_user.id),
                    details=f"Renamed user ID {target_user.id} from '{old_username}' to '{new_username}'",
                )
            )

    if req.password:
        target_user.password_hash = AuthManager.hash_password(req.password)
        changes_summary.append("Password reset")
        db.add(
            AuditLog(
                username=audit_actor,
                org_id=target_user.org_id,
                action="RESET_USER_PASSWORD",
                target_type="user",
                target_id=str(target_user.id),
                ip_address=get_client_ip(request),
                details=f"Password reset for user '{target_user.username}' by '{audit_actor}'",
            )
        )
    if req.role and req.role != prev_role:
        target_user.role = req.role
        changes_summary.append(f"Role updated to {req.role}")
    if req.org_id is not None and current_user.role == "superadmin":
        target_org = db.query(Organization).filter(Organization.id == req.org_id).first()
        if not target_org or target_org.slug == "default":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Users cannot be assigned to the virtual Default tenant. Please select a user-created tenant organization.",
            )
        if target_org.id != target_user.org_id:
            target_user.org_id = target_org.id
            changes_summary.append(f"Organization updated to {target_org.name}")
        db.query(UserGroupPermission).filter(UserGroupPermission.user_id == target_user.id).delete()

    if req.all_groups_access is not None:
        target_user.all_groups_access = bool(req.all_groups_access)
    if req.include_ungrouped is not None:
        target_user.include_ungrouped = bool(req.include_ungrouped)

    if target_user.role != "group_operator":
        target_user.all_groups_access = False
        target_user.include_ungrouped = False
        db.query(UserGroupPermission).filter(UserGroupPermission.user_id == user_id).delete()
        db.query(TeamMember).filter(TeamMember.user_id == target_user.id).delete()
    else:
        if target_user.all_groups_access:
            target_user.include_ungrouped = False
            db.query(UserGroupPermission).filter(UserGroupPermission.user_id == user_id).delete()
        elif req.group_ids is not None:
            db.query(UserGroupPermission).filter(UserGroupPermission.user_id == user_id).delete()
            for gid in req.group_ids:
                g = db.query(NodeGroup).filter(
                    NodeGroup.id == gid, NodeGroup.org_id == target_user.org_id
                ).first()
                if g:
                    db.add(UserGroupPermission(user_id=target_user.id, group_id=gid))

        if prev_org_id != target_user.org_id:
            db.query(TeamMember).filter(TeamMember.user_id == target_user.id).delete()
        if target_user.org_id:
            ensure_default_team_for_org(db, target_user.org_id)

    db.commit()

    email_notification = None
    if req.send_notification_email:
        if not target_user.email:
            email_notification = {
                "requested": True,
                "sent": False,
                "source": None,
                "recipient": None,
                "error": "User has no email address configured.",
            }
        else:
            org_obj = (
                db.query(Organization).filter(Organization.id == target_user.org_id).first()
                if target_user.org_id
                else None
            )
            try:
                email_notification = send_user_access_email(
                    db=db,
                    actor=current_user,
                    request=request,
                    target_user=target_user,
                    org_name=org_obj.name if org_obj else None,
                    event_type="updated",
                    plain_password=req.password if req.password else None,
                    changes_summary=changes_summary or None,
                    mail_source=req.mail_source,
                    lang=req.lang,
                )
            except PermissionError as exc:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))

            db.add(
                AuditLog(
                    username=audit_actor,
                    org_id=target_user.org_id,
                    action="EMAIL_SENT" if email_notification.get("sent") else "EMAIL_FAILED",
                    target_type="email",
                    target_id=str(target_user.id),
                    ip_address=get_client_ip(request),
                    details=(
                        f"Account update email for '{target_user.username}' to '{target_user.email}' "
                        f"(source={email_notification.get('source') or 'none'}): "
                        f"{'sent' if email_notification.get('sent') else email_notification.get('error')}"
                    ),
                )
            )
            db.commit()

    return {
        "status": "ok",
        "message": "User updated",
        "email_notification": email_notification,
    }


@router.post("/users/{user_id}/send-access-email")
def send_user_access_email_route(
    user_id: int,
    req: SendUserAccessEmailRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Send account access instructions (portal URL, username, tenant, role) to a user via authorized SMTP."""
    if current_user.role not in ("superadmin", "org_admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can send access emails.",
        )

    if current_user.role != "superadmin" and (req.mail_source or "").strip().lower() == "owner":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tenants are not permitted to send emails via the Platform Owner SMTP server.",
        )

    target_user = db.query(User).filter(User.id == user_id).first()
    if not target_user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    if current_user.role != "superadmin":
        if target_user.org_id != current_user.org_id or target_user.role != "group_operator":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied to send email to this user.",
            )

    if not target_user.email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User has no email address configured.",
        )

    org_obj = (
        db.query(Organization).filter(Organization.id == target_user.org_id).first()
        if target_user.org_id
        else None
    )

    try:
        result = send_user_access_email(
            db=db,
            actor=current_user,
            request=request,
            target_user=target_user,
            org_name=org_obj.name if org_obj else None,
            event_type="resend",
            plain_password=None,
            changes_summary=None,
            mail_source=req.mail_source,
            lang=req.lang,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))

    db.add(
        AuditLog(
            username=get_audit_username(request, current_user),
            org_id=target_user.org_id,
            action="EMAIL_SENT" if result.get("sent") else "EMAIL_FAILED",
            target_type="email",
            target_id=str(target_user.id),
            ip_address=get_client_ip(request),
            details=(
                f"Access instructions email for '{target_user.username}' to '{target_user.email}' "
                f"(source={result.get('source') or 'none'}): "
                f"{'sent' if result.get('sent') else result.get('error')}"
            ),
        )
    )
    db.commit()

    if not result.get("sent"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=result.get("error") or "Failed to send access instructions email.",
        )

    return {"status": "ok", "email_notification": result}


@router.delete("/users/{user_id}")
def delete_user(
    user_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    target_user = db.query(User).filter(User.id == user_id).first()
    if not target_user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    if current_user.id == target_user.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot delete own account")

    if current_user.role != "superadmin" and (
        current_user.role != "org_admin" or current_user.org_id != target_user.org_id
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    if current_user.role != "superadmin" and target_user.role != "group_operator":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only superadmin can delete a Tenant Administrator",
        )

    db.delete(target_user)
    db.commit()
    return {"status": "ok", "message": f"User {user_id} deleted"}


# =========================================================================
# Enrollment Tokens Endpoints
# =========================================================================

@router.post("/enrollment-tokens")
def create_enrollment_token(
    req: CreateTokenRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if current_user.role != "superadmin" and (
        current_user.role != "org_admin" or current_user.org_id != req.org_id
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    token_string = f"ch_enr_{secrets.token_hex(24)}"
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(hours=req.validity_hours)

    token = EnrollmentToken(
        token=token_string,
        org_id=req.org_id,
        group_id=req.group_id,
        expires_at=expires_at,
    )
    db.add(token)
    db.commit()

    return {
        "status": "ok",
        "token": token_string,
        "expires_at": expires_at.isoformat(),
        "org_id": req.org_id,
        "group_id": req.group_id,
    }


@router.get("/enrollment-tokens")
def list_enrollment_tokens(
    org_id: Optional[int] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(EnrollmentToken).filter(EnrollmentToken.used == False)
    if current_user.role == "superadmin":
        if org_id:
            query = query.filter(EnrollmentToken.org_id == org_id)
    else:
        query = query.filter(EnrollmentToken.org_id == current_user.org_id)

    tokens = query.order_by(EnrollmentToken.created_at.desc()).all()
    now = datetime.now(timezone.utc)
    return [
        {
            "id": t.id,
            "token": t.token,
            "org_id": t.org_id,
            "group_id": t.group_id,
            "expires_at": t.expires_at.isoformat(),
            "expired": t.expires_at < now,
            "created_at": t.created_at.isoformat(),
        }
        for t in tokens
    ]


@router.delete("/enrollment-tokens/{token_id}")
def delete_enrollment_token(
    token_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    token = db.query(EnrollmentToken).filter(EnrollmentToken.id == token_id).first()
    if not token:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Token not found")

    if current_user.role != "superadmin" and (
        current_user.role != "org_admin" or current_user.org_id != token.org_id
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    db.delete(token)
    db.commit()
    return {"status": "ok", "message": "Enrollment token deleted"}


# =========================================================================
# Enrolled Nodes Endpoints
# =========================================================================

@router.get("/nodes")
def list_nodes(
    org_id: Optional[int] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(EnrolledNode)
    if current_user.role == "superadmin":
        if org_id:
            query = query.filter(EnrolledNode.org_id == org_id)
    else:
        query = query.filter(EnrolledNode.org_id == current_user.org_id)

    nodes = query.all()
    accessible_nodes = [
        n for n in nodes if AuthManager.can_user_access_node(db, current_user, n)
    ]

    result = []
    for n in accessible_nodes:
        vitality = telemetry_collector.get_node_vitality(n.node_id, n.current_version)
        if getattr(n, "is_unlinked", False):
            vitality["status"] = "unlinked"
        icon_display = n.icon_data
        if not icon_display:
            t_payload = telemetry_collector.get_latest_payload(n.node_id)
            if t_payload:
                t_path = t_payload.get("logo_path")
                t_text = t_payload.get("logo_text")
                is_reachable = vitality.get("status") not in ("offline", "unlinked")
                if t_path and is_reachable:
                    icon_display = f"/proxy/{n.node_id}{t_path}"
                elif t_text:
                    icon_display = t_text.strip().upper()

        result.append(
            {
                "id": n.id,
                "node_id": n.node_id,
                "name": n.name,
                "org_id": n.org_id,
                "group_id": n.group_id,
                "icon_data": icon_display,
                "current_version": n.current_version,
                "last_seen_at": n.last_seen_at.isoformat() if n.last_seen_at else None,
                "vitality": vitality,
            }
        )
    return result


@router.patch("/nodes/{node_id}")
@router.put("/nodes/{node_id}")
def update_node(
    node_id: str,
    req: UpdateNodeRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    node = db.query(EnrolledNode).filter(EnrolledNode.node_id == node_id).first()
    if not node:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Node not found")

    if not AuthManager.can_user_access_node(db, current_user, node) or current_user.role == "group_operator":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    if req.org_id is not None and current_user.role == "superadmin":
        target_org = db.query(Organization).filter(Organization.id == req.org_id).first()
        if target_org:
            node.org_id = target_org.id
            if req.group_id is None:
                node.group_id = None
    if req.name is not None:
        node.name = req.name.strip()
    if req.group_id is not None:
        if req.group_id == 0 or req.group_id == -1:
            node.group_id = None
        else:
            g = db.query(NodeGroup).filter(NodeGroup.id == req.group_id, NodeGroup.org_id == node.org_id).first()
            if g:
                node.group_id = g.id
    if req.icon_data is not None:
        node.icon_data = req.icon_data

    db.commit()
    return {"status": "ok", "node": {"node_id": node.node_id, "name": node.name, "group_id": node.group_id}}


@router.delete("/nodes/{node_id}")
async def delete_node(
    node_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    node = db.query(EnrolledNode).filter(EnrolledNode.node_id == node_id).first()
    if not node:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Node not found")

    if current_user.role != "superadmin" and (
        current_user.role != "org_admin" or current_user.org_id != node.org_id
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    # Actively notify remote node over active tunnel if connected and revoke it
    from backend.core.tunnel_server import tunnel_server
    await tunnel_server.revoke_node(node_id, reason=f"Deleted by {current_user.username}")

    telemetry_collector.mark_disconnected(node_id)
    db.delete(node)
    db.commit()
    return {"status": "ok", "message": f"Node {node_id} removed"}


@router.get("/nodes/{node_id}/sso-url")
def get_node_sso_url(
    node_id: str,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    node = db.query(EnrolledNode).filter(EnrolledNode.node_id == node_id).first()
    if not node:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Node not found")

    if not AuthManager.can_user_access_node(db, current_user, node):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied to this node")

    audit_user = get_audit_username(request, current_user)
    assertion = AuthManager.create_sso_assertion(
        node_id=node.node_id,
        tunnel_secret=node.tunnel_secret,
        username=audit_user,
        ttl_seconds=60,
    )

    client_ip = request.client.host if request.client else None
    appliance_label = node.name or node.node_id
    db.add(
        AuditLog(
            username=audit_user,
            org_id=node.org_id,
            node_id=node.node_id,
            channel="cloudhub",
            action="NODE_SESSION_START",
            target_type="node",
            target_id=node.node_id,
            ip_address=client_ip,
            details=f"Operator '{audit_user}' opened remote session to appliance '{appliance_label}'",
        )
    )
    db.commit()

    sso_path = f"/proxy/{node.node_id}/?sso_assertion={quote(assertion, safe='')}"
    return {
        "status": "ok",
        "node_id": node.node_id,
        "sso_path": sso_path,
        "expires_in": 60,
    }


@router.post("/nodes/{node_id}/lcd-locator")
async def toggle_node_lcd_locator(
    node_id: str,
    req: LcdLocatorRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    node = db.query(EnrolledNode).filter(EnrolledNode.node_id == node_id).first()
    if not node:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Node not found")

    if not AuthManager.can_user_access_node(db, current_user, node):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied to this node")

    from backend.core.tunnel_server import tunnel_server
    import json

    assertion = AuthManager.create_sso_assertion(
        node_id=node.node_id,
        tunnel_secret=node.tunnel_secret,
        username=current_user.username,
        ttl_seconds=60,
    )

    body_bytes = json.dumps({"active": req.active}).encode("utf-8")
    headers = {"content-type": "application/json"}

    try:
        status_code, resp_headers, resp_bytes = await tunnel_server.forward_http(
            node_id=node.node_id,
            method="POST",
            path="/api/lcd/locator",
            query="",
            headers=headers,
            body=body_bytes,
            sso_assertion=assertion,
            timeout=10.0,
        )
    except ConnectionError:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Appliance '{node.name or node.node_id}' is offline or tunnel disconnected",
        )
    except TimeoutError:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="Timeout communicating with appliance LCD subsystem",
        )

    if status_code >= 400:
        err_msg = "Failed to toggle locator on appliance"
        try:
            err_data = json.loads(resp_bytes.decode("utf-8"))
            err_msg = err_data.get("detail", err_msg)
        except Exception:
            pass
        raise HTTPException(status_code=status_code, detail=err_msg)

    telemetry_collector.set_lcd_locator_state(node.node_id, req.active)

    return {
        "status": "ok",
        "node_id": node.node_id,
        "active": req.active,
    }
