"""Multi-tenant SMTP configuration, isolation enforcement, and transactional email delivery."""

import re
import json
import html
import base64
import hashlib
import logging
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr
from typing import Any, Dict, List, Optional, Tuple
from cryptography.fernet import Fernet, InvalidToken
from fastapi import Request
from sqlalchemy.orm import Session

from backend.core.auth_manager import DEFAULT_SERVER_SECRET
from backend.database.models import Organization, SmtpConfig, SystemSettings, User
from backend.services.cert_manager import cert_manager

logger = logging.getLogger("cloudhub.services.email")

EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
ENC_PREFIX = "enc:v1:"


def _get_fernet() -> Fernet:
    """Build deterministic Fernet cipher derived from server secret."""
    key_material = hashlib.sha256(
        f"{DEFAULT_SERVER_SECRET}:cloudhub-smtp".encode("utf-8")
    ).digest()
    return Fernet(base64.urlsafe_b64encode(key_material))


def encrypt_smtp_password(plain: str) -> str:
    """Encrypt an SMTP password for storage at rest."""
    if not plain:
        return ""
    token = _get_fernet().encrypt(plain.encode("utf-8")).decode("utf-8")
    return f"{ENC_PREFIX}{token}"


def decrypt_smtp_password(stored: str) -> str:
    """Decrypt a stored SMTP password."""
    if not stored:
        return ""
    if stored.startswith(ENC_PREFIX):
        raw_token = stored[len(ENC_PREFIX):]
        try:
            return _get_fernet().decrypt(raw_token.encode("utf-8")).decode("utf-8")
        except InvalidToken:
            logger.warning("Failed to decrypt stored SMTP password (secret key mismatch).")
            return ""
    return stored


def normalize_email(raw: Optional[str]) -> Optional[str]:
    """Validate and normalize an email address, returning None when blank."""
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if len(cleaned) > 255 or not EMAIL_REGEX.match(cleaned):
        raise ValueError("Invalid email address format")
    return cleaned


def scope_key_for(scope: str, org_id: Optional[int]) -> str:
    """Build canonical unique scope key for SmtpConfig rows."""
    if scope == "owner":
        return "owner"
    if org_id is None:
        raise ValueError("org_id is required for tenant SMTP scope")
    return f"org:{int(org_id)}"


def is_config_usable(record: Optional[SmtpConfig]) -> bool:
    """Return True when an SMTP configuration is enabled and has a host."""
    return bool(record and record.enabled and (record.smtp_host or "").strip())


def serialize_smtp_config(
    record: Optional[SmtpConfig], scope: str, org_id: Optional[int]
) -> Dict[str, Any]:
    """Serialize an SmtpConfig row with masked secret for API responses."""
    has_password = bool(record and record.smtp_password_enc)
    return {
        "scope": scope,
        "org_id": None if scope == "owner" else org_id,
        "enabled": bool(record.enabled) if record else False,
        "smtp_host": (record.smtp_host or "") if record else "",
        "smtp_port": int(record.smtp_port) if record and record.smtp_port else 587,
        "smtp_encryption": (record.smtp_encryption or "tls") if record else "tls",
        "smtp_user": (record.smtp_user or "") if record else "",
        "smtp_password": "*****" if has_password else "",
        "has_password": has_password,
        "sender_email": (record.sender_email or "") if record else "",
        "sender_name": (record.sender_name or "") if record else "",
        "test_recipient_email": (record.test_recipient_email or "") if record else "",
        "updated_at": record.updated_at.isoformat() if record and record.updated_at else None,
    }


def _sender_summary(record: Optional[SmtpConfig]) -> str:
    if not record:
        return ""
    return (record.sender_email or record.smtp_user or "").strip()


def get_email_availability(
    db: Session, actor: User, target_org_id: Optional[int]
) -> Dict[str, Any]:
    """
    Inspect which SMTP sources are configured and allowed for the caller.
    Enforces strict tenant isolation: non-superadmins NEVER see Platform Owner SMTP availability.
    """
    if actor.role != "superadmin":
        tenant_rec = (
            db.query(SmtpConfig)
            .filter(SmtpConfig.scope_key == f"org:{actor.org_id}")
            .first()
            if actor.org_id
            else None
        )
        tenant_usable = is_config_usable(tenant_rec)
        return {
            "can_send": tenant_usable,
            "owner_enabled": False,
            "owner_sender": "",
            "tenant_enabled": tenant_usable,
            "tenant_sender": _sender_summary(tenant_rec) if tenant_usable else "",
            "allowed_sources": ["tenant"] if tenant_usable else [],
        }

    owner_rec = db.query(SmtpConfig).filter(SmtpConfig.scope_key == "owner").first()
    owner_usable = is_config_usable(owner_rec)

    tenant_rec = (
        db.query(SmtpConfig)
        .filter(SmtpConfig.scope_key == f"org:{int(target_org_id)}")
        .first()
        if target_org_id
        else None
    )
    tenant_usable = is_config_usable(tenant_rec)

    allowed_sources: List[str] = []
    if tenant_usable:
        allowed_sources.append("tenant")
    if owner_usable:
        allowed_sources.append("owner")

    return {
        "can_send": bool(allowed_sources),
        "owner_enabled": owner_usable,
        "owner_sender": _sender_summary(owner_rec) if owner_usable else "",
        "tenant_enabled": tenant_usable,
        "tenant_sender": _sender_summary(tenant_rec) if tenant_usable else "",
        "allowed_sources": allowed_sources,
    }


def resolve_smtp_for_delivery(
    db: Session,
    actor: User,
    target_org_id: Optional[int],
    mail_source: Optional[str],
) -> Tuple[Optional[SmtpConfig], Optional[str], Optional[str]]:
    """
    Resolve authorized SMTP record for outgoing user mail.
    Raises PermissionError if a tenant user attempts to use Platform Owner SMTP.
    """
    requested = (mail_source or "").strip().lower()

    if actor.role != "superadmin":
        if requested == "owner":
            raise PermissionError(
                "Tenants are not permitted to send emails via the Platform Owner SMTP server."
            )
        if not actor.org_id:
            return None, None, "Tenant organization is required to send emails."
        tenant_rec = (
            db.query(SmtpConfig)
            .filter(SmtpConfig.scope_key == f"org:{actor.org_id}")
            .first()
        )
        if not is_config_usable(tenant_rec):
            return None, None, "Tenant SMTP server is not configured or enabled."
        return tenant_rec, "tenant", None

    # Superadmin routing
    if requested == "owner":
        owner_rec = db.query(SmtpConfig).filter(SmtpConfig.scope_key == "owner").first()
        if not is_config_usable(owner_rec):
            return None, None, "Platform Owner SMTP server is not configured or enabled."
        return owner_rec, "owner", None

    if requested == "tenant":
        if not target_org_id:
            return None, None, "Tenant organization ID is required when mail_source='tenant'."
        tenant_rec = (
            db.query(SmtpConfig)
            .filter(SmtpConfig.scope_key == f"org:{int(target_org_id)}")
            .first()
        )
        if not is_config_usable(tenant_rec):
            return None, None, "Selected tenant SMTP server is not configured or enabled."
        return tenant_rec, "tenant", None

    # Auto mode for superadmin: prefer tenant SMTP if enabled, else fall back to owner SMTP
    if target_org_id:
        tenant_rec = (
            db.query(SmtpConfig)
            .filter(SmtpConfig.scope_key == f"org:{int(target_org_id)}")
            .first()
        )
        if is_config_usable(tenant_rec):
            return tenant_rec, "tenant", None

    owner_rec = db.query(SmtpConfig).filter(SmtpConfig.scope_key == "owner").first()
    if is_config_usable(owner_rec):
        return owner_rec, "owner", None

    return None, None, "Neither Tenant nor Platform Owner SMTP server is configured and enabled."


def dispatch_email(
    smtp_params: Dict[str, Any],
    recipient: str,
    subject: str,
    text_body: str,
    html_body: Optional[str] = None,
) -> Tuple[bool, str]:
    """Send a single email using synchronous smtplib matching ffmpeg-gui semantics."""
    host = str(smtp_params.get("smtp_host") or "").strip()
    if not host:
        return False, "SMTP server host is required."

    clean_recipient = str(recipient or "").strip()
    if not clean_recipient:
        return False, "Recipient email address is required."

    port = int(smtp_params.get("smtp_port") or 587)
    enc = str(smtp_params.get("smtp_encryption") or "tls").lower()
    user = str(smtp_params.get("smtp_user") or "").strip()
    password = str(smtp_params.get("smtp_password") or "")
    sender_email = str(
        smtp_params.get("sender_email") or user or "noreply@cloudhub.local"
    ).strip()
    sender_name = str(smtp_params.get("sender_name") or "").strip()

    from_header = formataddr((sender_name, sender_email)) if sender_name else sender_email

    msg = MIMEMultipart("alternative")
    msg["From"] = from_header
    msg["To"] = clean_recipient
    msg["Subject"] = subject
    msg.attach(MIMEText(text_body, "plain", "utf-8"))
    if html_body:
        msg.attach(MIMEText(html_body, "html", "utf-8"))

    try:
        if enc == "ssl":
            server = smtplib.SMTP_SSL(host, port, timeout=10)
        else:
            server = smtplib.SMTP(host, port, timeout=10)

        with server:
            if enc == "tls":
                server.starttls()
            if user and password:
                server.login(user, password)
            server.send_message(msg)

        return True, "Notification sent successfully."
    except Exception as exc:
        logger.error("Failed to dispatch email to %s via %s:%s: %s", clean_recipient, host, port, exc)
        return False, str(exc)


def _normalize_lang(lang: Optional[str]) -> str:
    code = (lang or "en").strip().lower()[:2]
    return code if code in ("en", "es", "ca") else "en"


def _get_hub_settings_map(db: Session) -> Dict[str, Any]:
    records = (
        db.query(SystemSettings)
        .filter(
            SystemSettings.key.in_(
                ["hub_name", "hub_domain", "ssl_enabled", "http_port", "https_port"]
            )
        )
        .all()
    )
    out: Dict[str, Any] = {}
    for rec in records:
        try:
            out[rec.key] = json.loads(rec.value)
        except Exception:
            out[rec.key] = rec.value
    return out


def resolve_platform_url(db: Session, request: Optional[Request]) -> str:
    """Resolve the public CloudHub portal URL for inclusion in notification emails."""
    cfg = _get_hub_settings_map(db)
    domain = str(cfg.get("hub_domain") or "").strip()
    ssl_active = bool(cfg.get("ssl_enabled", False) and cert_manager.get_cert_status().get("valid"))

    if domain and domain.lower() not in ("localhost", "127.0.0.1", "0.0.0.0"):
        scheme = "https" if ssl_active else "http"
        port = int(cfg.get("https_port", 9443) if ssl_active else cfg.get("http_port", 9000))
        if (scheme == "https" and port == 443) or (scheme == "http" and port == 80):
            return f"{scheme}://{domain}"
        return f"{scheme}://{domain}:{port}"

    if request is not None:
        proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "http").split(",")[0].strip()
        fwd_host = (request.headers.get("x-forwarded-host") or "").split(",")[0].strip()
        if fwd_host:
            return f"{proto}://{fwd_host}"
        base = str(request.base_url).rstrip("/")
        if base:
            return base

    return "http://localhost:9000"


_TEST_COPY = {
    "en": {
        "subject": "[{hub_name}] SMTP Connection Test ({scope_label})",
        "title": "SMTP Test Notification",
        "intro": "Your SMTP configuration for {scope_label} on {hub_name} is working properly.",
        "status": "Status: Operational",
    },
    "es": {
        "subject": "[{hub_name}] Prueba de conexión SMTP ({scope_label})",
        "title": "Notificación de prueba SMTP",
        "intro": "Tu configuración SMTP para {scope_label} en {hub_name} funciona correctamente.",
        "status": "Estado: Operativo",
    },
    "ca": {
        "subject": "[{hub_name}] Prova de connexió SMTP ({scope_label})",
        "title": "Notificació de prova SMTP",
        "intro": "La teva configuració SMTP per a {scope_label} a {hub_name} funciona correctament.",
        "status": "Estat: Operatiu",
    },
}


def send_test_email(
    smtp_params: Dict[str, Any],
    recipient: str,
    scope_label: str,
    hub_name: str = "ffmpeg-gui CloudHub",
    lang: str = "en",
) -> Tuple[bool, str]:
    """Send an immediate SMTP verification email."""
    copy = _TEST_COPY[_normalize_lang(lang)]
    subject = copy["subject"].format(hub_name=hub_name, scope_label=scope_label)
    intro = copy["intro"].format(hub_name=hub_name, scope_label=scope_label)
    text_body = f"{copy['title']}\n\n{intro}\n{copy['status']}\n"
    html_body = (
        f"<div style=\"font-family:sans-serif;max-width:560px;margin:0 auto;padding:24px;"
        f"background:#0f172a;color:#e2e8f0;border-radius:12px;border:1px solid #334155;\">"
        f"<h2 style=\"margin:0 0 12px;color:#d4ff5b;\">{html.escape(copy['title'])}</h2>"
        f"<p style=\"margin:0 0 12px;line-height:1.5;\">{html.escape(intro)}</p>"
        f"<p style=\"margin:0;font-size:12px;color:#94a3b8;\">{html.escape(copy['status'])}</p>"
        f"</div>"
    )
    return dispatch_email(smtp_params, recipient, subject, text_body, html_body)


_ACCESS_COPY = {
    "en": {
        "welcome_subject": "[{org_label}] Your CloudHub Account Credentials",
        "updated_subject": "[{org_label}] Your CloudHub Account Has Been Updated",
        "resend_subject": "[{org_label}] CloudHub Access Information",
        "welcome_heading": "Welcome to {hub_name}",
        "updated_heading": "Account Updated on {hub_name}",
        "resend_heading": "Access Details for {hub_name}",
        "welcome_intro": "An administrator has created your access account for organization {org_label}.",
        "updated_intro": "An administrator has updated your account settings for organization {org_label}.",
        "resend_intro": "Here is a summary of your CloudHub access information for organization {org_label}.",
        "portal_url": "Portal URL",
        "organization": "Organization",
        "username": "Username",
        "role": "Role",
        "password": "Password",
        "changes": "Updated Details",
        "open_portal": "Open CloudHub Portal",
        "security_note": "For security, change your password after signing in if it was provisioned by an administrator.",
        "roles": {
            "org_admin": "Tenant Administrator",
            "group_operator": "Operator",
            "superadmin": "Platform Owner",
        },
    },
    "es": {
        "welcome_subject": "[{org_label}] Credenciales de acceso a CloudHub",
        "updated_subject": "[{org_label}] Tu cuenta de CloudHub ha sido actualizada",
        "resend_subject": "[{org_label}] Información de acceso a CloudHub",
        "welcome_heading": "Bienvenido a {hub_name}",
        "updated_heading": "Cuenta actualizada en {hub_name}",
        "resend_heading": "Datos de acceso a {hub_name}",
        "welcome_intro": "Un administrador ha creado tu cuenta de acceso para la organización {org_label}.",
        "updated_intro": "Un administrador ha actualizado la configuración de tu cuenta en la organización {org_label}.",
        "resend_intro": "Aquí tienes el resumen de tu información de acceso a CloudHub para la organización {org_label}.",
        "portal_url": "URL del Portal",
        "organization": "Organización",
        "username": "Usuario",
        "role": "Rol",
        "password": "Contraseña",
        "changes": "Cambios aplicados",
        "open_portal": "Abrir Portal CloudHub",
        "security_note": "Por seguridad, cambia tu contraseña después de iniciar sesión si ha sido asignada por un administrador.",
        "roles": {
            "org_admin": "Administrador de Tenant",
            "group_operator": "Operador",
            "superadmin": "Propietario de Plataforma",
        },
    },
    "ca": {
        "welcome_subject": "[{org_label}] Credencials d'accés a CloudHub",
        "updated_subject": "[{org_label}] El teu compte de CloudHub s'ha actualitzat",
        "resend_subject": "[{org_label}] Informació d'accés a CloudHub",
        "welcome_heading": "Benvingut a {hub_name}",
        "updated_heading": "Compte actualitzat a {hub_name}",
        "resend_heading": "Dades d'accés a {hub_name}",
        "welcome_intro": "Un administrador ha creat el teu compte d'accés per a l'organització {org_label}.",
        "updated_intro": "Un administrador ha actualitzat la configuració del teu compte a l'organització {org_label}.",
        "resend_intro": "Aquí tens el resum de la teva informació d'accés a CloudHub per a l'organització {org_label}.",
        "portal_url": "URL del Portal",
        "organization": "Organització",
        "username": "Usuari",
        "role": "Rol",
        "password": "Contrasenya",
        "changes": "Canvis aplicats",
        "open_portal": "Obrir Portal CloudHub",
        "security_note": "Per seguretat, canvia la contrasenya després d'iniciar sessió si te l'ha assignada un administrador.",
        "roles": {
            "org_admin": "Administrador de Tenant",
            "group_operator": "Operador",
            "superadmin": "Propietari de Plataforma",
        },
    },
}


def send_user_access_email(
    db: Session,
    actor: User,
    request: Optional[Request],
    target_user: User,
    org_name: Optional[str],
    event_type: str,
    plain_password: Optional[str] = None,
    changes_summary: Optional[List[str]] = None,
    mail_source: Optional[str] = None,
    lang: str = "en",
) -> Dict[str, Any]:
    """
    Build and dispatch a user welcome / update / access-summary email using strictly
    authorized SMTP configuration for the actor and target tenant.
    Raises PermissionError if a tenant actor tries to use Platform Owner SMTP.
    """
    config_rec, resolved_source, err_reason = resolve_smtp_for_delivery(
        db=db,
        actor=actor,
        target_org_id=target_user.org_id,
        mail_source=mail_source,
    )

    recipient = (target_user.email or "").strip()
    if not recipient:
        return {
            "requested": True,
            "sent": False,
            "source": resolved_source,
            "recipient": None,
            "error": "User has no email address configured.",
        }

    if config_rec is None:
        return {
            "requested": True,
            "sent": False,
            "source": None,
            "recipient": recipient,
            "error": err_reason or "No SMTP configuration available.",
        }

    cfg_map = _get_hub_settings_map(db)
    hub_name = str(cfg_map.get("hub_name") or "ffmpeg-gui CloudHub")
    portal_url = resolve_platform_url(db, request)

    lang_code = _normalize_lang(lang)
    copy = _ACCESS_COPY[lang_code]
    evt = event_type if event_type in ("welcome", "updated", "resend") else "resend"

    org_label = org_name or hub_name
    role_label = copy["roles"].get(target_user.role, target_user.role)

    subject = copy[f"{evt}_subject"].format(org_label=org_label)
    heading = copy[f"{evt}_heading"].format(hub_name=hub_name)
    intro = copy[f"{evt}_intro"].format(org_label=org_label)

    lines = [
        heading,
        "=" * len(heading),
        "",
        intro,
        "",
        f"{copy['portal_url']}: {portal_url}",
        f"{copy['organization']}: {org_label}",
        f"{copy['username']}: {target_user.username}",
        f"{copy['role']}: {role_label}",
    ]
    if plain_password:
        lines.append(f"{copy['password']}: {plain_password}")
    if changes_summary:
        lines.append("")
        lines.append(f"{copy['changes']}:")
        for item in changes_summary:
            lines.append(f"- {item}")

    lines.extend(["", copy["security_note"], ""])
    text_body = "\n".join(lines)

    rows_html = [
        f"<tr><td style=\"padding:6px 12px;color:#94a3b8;font-size:12px;\">{html.escape(copy['portal_url'])}</td>"
        f"<td style=\"padding:6px 12px;font-family:monospace;font-size:13px;\"><a href=\"{html.escape(portal_url)}\" style=\"color:#d4ff5b;\">{html.escape(portal_url)}</a></td></tr>",
        f"<tr><td style=\"padding:6px 12px;color:#94a3b8;font-size:12px;\">{html.escape(copy['organization'])}</td>"
        f"<td style=\"padding:6px 12px;font-size:13px;\">{html.escape(org_label)}</td></tr>",
        f"<tr><td style=\"padding:6px 12px;color:#94a3b8;font-size:12px;\">{html.escape(copy['username'])}</td>"
        f"<td style=\"padding:6px 12px;font-family:monospace;font-weight:bold;font-size:13px;\">{html.escape(target_user.username)}</td></tr>",
        f"<tr><td style=\"padding:6px 12px;color:#94a3b8;font-size:12px;\">{html.escape(copy['role'])}</td>"
        f"<td style=\"padding:6px 12px;font-size:13px;\">{html.escape(role_label)}</td></tr>",
    ]
    if plain_password:
        rows_html.append(
            f"<tr><td style=\"padding:6px 12px;color:#94a3b8;font-size:12px;\">{html.escape(copy['password'])}</td>"
            f"<td style=\"padding:6px 12px;font-family:monospace;font-weight:bold;color:#fbbf24;font-size:13px;\">{html.escape(plain_password)}</td></tr>"
        )

    changes_html = ""
    if changes_summary:
        items_li = "".join(f"<li>{html.escape(c)}</li>" for c in changes_summary)
        changes_html = (
            f"<div style=\"margin-top:16px;padding:12px;background:#1e293b;border-radius:8px;\">"
            f"<div style=\"font-size:12px;font-weight:bold;color:#94a3b8;margin-bottom:6px;\">{html.escape(copy['changes'])}</div>"
            f"<ul style=\"margin:0;padding-left:18px;font-size:13px;line-height:1.5;\">{items_li}</ul>"
            f"</div>"
        )

    html_body = (
        f"<div style=\"font-family:sans-serif;max-width:600px;margin:0 auto;padding:24px;"
        f"background:#0f172a;color:#e2e8f0;border-radius:12px;border:1px solid #334155;\">"
        f"<h2 style=\"margin:0 0 10px;color:#d4ff5b;\">{html.escape(heading)}</h2>"
        f"<p style=\"margin:0 0 18px;line-height:1.5;font-size:14px;\">{html.escape(intro)}</p>"
        f"<table style=\"width:100%;border-collapse:collapse;background:#1e293b;border-radius:8px;overflow:hidden;\">"
        f"{''.join(rows_html)}"
        f"</table>"
        f"{changes_html}"
        f"<div style=\"margin:20px 0 14px;\">"
        f"<a href=\"{html.escape(portal_url)}\" style=\"display:inline-block;padding:10px 18px;background:#d4ff5b;color:#0f172a;text-decoration:none;font-weight:bold;border-radius:8px;font-size:13px;\">{html.escape(copy['open_portal'])}</a>"
        f"</div>"
        f"<p style=\"margin:0;font-size:12px;color:#94a3b8;line-height:1.4;\">{html.escape(copy['security_note'])}</p>"
        f"</div>"
    )

    smtp_params = {
        "smtp_host": config_rec.smtp_host,
        "smtp_port": config_rec.smtp_port,
        "smtp_encryption": config_rec.smtp_encryption,
        "smtp_user": config_rec.smtp_user,
        "smtp_password": decrypt_smtp_password(config_rec.smtp_password_enc),
        "sender_email": config_rec.sender_email,
        "sender_name": config_rec.sender_name,
    }

    ok, msg = dispatch_email(
        smtp_params=smtp_params,
        recipient=recipient,
        subject=subject,
        text_body=text_body,
        html_body=html_body,
    )

    return {
        "requested": True,
        "sent": ok,
        "source": resolved_source,
        "recipient": recipient,
        "error": None if ok else msg,
    }
