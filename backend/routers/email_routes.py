"""Scoped Email & SMTP configuration routes with strict multi-tenant isolation."""

import logging
from typing import Optional, Tuple
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.database.db import get_db
from backend.database.models import AuditLog, Organization, SmtpConfig, SystemSettings, User
from backend.routers.auth_routes import get_audit_username, get_client_ip, get_current_user
from backend.services.email_service import (
    decrypt_smtp_password,
    encrypt_smtp_password,
    get_email_availability,
    normalize_email,
    scope_key_for,
    send_test_email,
    serialize_smtp_config,
)

logger = logging.getLogger("cloudhub.api.email")
router = APIRouter(prefix="/api/hub/email", tags=["email"])


class UpdateSmtpConfigRequest(BaseModel):
    scope: str = Field("tenant", pattern="^(owner|tenant)$")
    org_id: Optional[int] = None
    enabled: bool = False
    smtp_host: str = ""
    smtp_port: int = Field(587, ge=1, le=65535)
    smtp_encryption: str = Field("tls", pattern="^(tls|ssl|none)$")
    smtp_user: str = ""
    smtp_password: Optional[str] = None
    sender_email: str = ""
    sender_name: str = ""
    test_recipient_email: str = ""


class TestSmtpConfigRequest(UpdateSmtpConfigRequest):
    lang: str = "en"


def _resolve_authorized_scope(
    current_user: User,
    requested_scope: str,
    requested_org_id: Optional[int],
    db: Session,
) -> Tuple[str, Optional[int], str]:
    """
    Validate caller RBAC and resolve canonical (scope, org_id, scope_label).
    Guarantees non-superadmins can NEVER inspect, modify, or test Platform Owner SMTP.
    """
    if current_user.role not in ("superadmin", "org_admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Platform Owner or Tenant Administrators can manage email settings.",
        )

    if current_user.role != "superadmin":
        if requested_scope == "owner":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only Platform Owner can manage global SMTP settings.",
            )
        if not current_user.org_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="User account is not associated with any tenant organization.",
            )
        if requested_org_id is not None and int(requested_org_id) != int(current_user.org_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied to another tenant's SMTP configuration.",
            )
        org = db.query(Organization).filter(Organization.id == current_user.org_id).first()
        label = org.name if org else f"Tenant #{current_user.org_id}"
        return "tenant", current_user.org_id, label

    # Superadmin path
    if requested_scope == "owner":
        return "owner", None, "Platform Owner"

    if requested_org_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="org_id is required when scope is 'tenant'.",
        )

    org = db.query(Organization).filter(Organization.id == int(requested_org_id)).first()
    if not org:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Tenant organization #{requested_org_id} not found.",
        )
    if org.slug == "default":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The virtual Default tenant does not support dedicated SMTP configuration.",
        )
    return "tenant", org.id, org.name


@router.get("/config")
def get_smtp_config(
    org_id: Optional[int] = Query(None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Retrieve SMTP configuration for Platform Owner (superadmin only) or a Tenant."""
    requested_scope = "owner" if (current_user.role == "superadmin" and org_id is None) else "tenant"
    effective_scope, effective_org_id, _ = _resolve_authorized_scope(
        current_user=current_user,
        requested_scope=requested_scope,
        requested_org_id=org_id,
        db=db,
    )
    key = scope_key_for(effective_scope, effective_org_id)
    record = db.query(SmtpConfig).filter(SmtpConfig.scope_key == key).first()
    return serialize_smtp_config(record, effective_scope, effective_org_id)


@router.put("/config")
def update_smtp_config(
    req: UpdateSmtpConfigRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Create or update scoped SMTP settings with password encryption at rest."""
    effective_scope, effective_org_id, scope_label = _resolve_authorized_scope(
        current_user=current_user,
        requested_scope=req.scope,
        requested_org_id=req.org_id,
        db=db,
    )

    try:
        clean_sender = normalize_email(req.sender_email) or ""
        clean_test_recipient = normalize_email(req.test_recipient_email) or ""
    except ValueError as err:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(err),
        )

    clean_host = req.smtp_host.strip()
    if req.enabled and not clean_host:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="SMTP server host is required when enabling email notifications.",
        )

    key = scope_key_for(effective_scope, effective_org_id)
    record = db.query(SmtpConfig).filter(SmtpConfig.scope_key == key).first()
    if not record:
        record = SmtpConfig(scope_key=key, org_id=effective_org_id)
        db.add(record)

    record.enabled = bool(req.enabled)
    record.smtp_host = clean_host
    record.smtp_port = int(req.smtp_port)
    record.smtp_encryption = req.smtp_encryption.lower()
    record.smtp_user = req.smtp_user.strip()
    record.sender_email = clean_sender
    record.sender_name = req.sender_name.strip()
    record.test_recipient_email = clean_test_recipient

    if req.smtp_password is not None and req.smtp_password != "*****":
        record.smtp_password_enc = (
            encrypt_smtp_password(req.smtp_password) if req.smtp_password else ""
        )

    db.add(
        AuditLog(
            username=get_audit_username(request, current_user),
            org_id=effective_org_id,
            action="UPDATE_SMTP_CONFIG",
            target_type="smtp_config",
            target_id=key,
            ip_address=get_client_ip(request),
            details=(
                f"Updated SMTP configuration for '{scope_label}' "
                f"(enabled={record.enabled}, host={record.smtp_host or '-'}, port={record.smtp_port}, enc={record.smtp_encryption})"
            ),
        )
    )
    db.commit()
    db.refresh(record)

    return {
        "status": "ok",
        "message": "SMTP configuration saved",
        "config": serialize_smtp_config(record, effective_scope, effective_org_id),
    }


@router.post("/test")
def test_smtp_config(
    req: TestSmtpConfigRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Send an immediate verification email using submitted parameters (preserving stored secret if masked)."""
    effective_scope, effective_org_id, scope_label = _resolve_authorized_scope(
        current_user=current_user,
        requested_scope=req.scope,
        requested_org_id=req.org_id,
        db=db,
    )

    clean_host = req.smtp_host.strip()
    if not clean_host:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="SMTP server host is required.",
        )

    try:
        clean_sender = normalize_email(req.sender_email) or ""
        clean_recipient = normalize_email(req.test_recipient_email)
    except ValueError as err:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(err),
        )

    if not clean_recipient:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Test recipient email address is required.",
        )

    key = scope_key_for(effective_scope, effective_org_id)
    stored_record = db.query(SmtpConfig).filter(SmtpConfig.scope_key == key).first()

    if req.smtp_password is None or req.smtp_password == "*****":
        effective_password = (
            decrypt_smtp_password(stored_record.smtp_password_enc) if stored_record else ""
        )
    else:
        effective_password = req.smtp_password

    hub_name_rec = db.query(SystemSettings).filter(SystemSettings.key == "hub_name").first()
    hub_name = (
        hub_name_rec.value.strip('"')
        if hub_name_rec and hub_name_rec.value
        else "ffmpeg-gui CloudHub"
    )

    ok, msg = send_test_email(
        smtp_params={
            "smtp_host": clean_host,
            "smtp_port": int(req.smtp_port),
            "smtp_encryption": req.smtp_encryption.lower(),
            "smtp_user": req.smtp_user.strip(),
            "smtp_password": effective_password,
            "sender_email": clean_sender,
            "sender_name": req.sender_name.strip(),
        },
        recipient=clean_recipient,
        scope_label=scope_label,
        hub_name=hub_name,
        lang=req.lang,
    )

    db.add(
        AuditLog(
            username=get_audit_username(request, current_user),
            org_id=effective_org_id,
            action="TEST_SMTP_CONFIG",
            target_type="smtp_config",
            target_id=key,
            ip_address=get_client_ip(request),
            details=f"SMTP test for '{scope_label}' to '{clean_recipient}': {'SUCCESS' if ok else f'FAILED ({msg})'}",
        )
    )
    db.commit()

    if not ok:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=msg)

    return {"status": "ok", "message": msg}


@router.get("/availability")
def email_availability(
    org_id: Optional[int] = Query(None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return authorized email delivery sources for the active actor and target tenant."""
    if current_user.role not in ("superadmin", "org_admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can inspect email delivery availability.",
        )

    if current_user.role != "superadmin":
        if org_id is not None and int(org_id) != int(current_user.org_id or 0):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied to another tenant's email availability.",
            )
        target_org_id = current_user.org_id
    else:
        target_org_id = org_id

    return get_email_availability(db=db, actor=current_user, target_org_id=target_org_id)
