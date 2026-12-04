"""Unit tests for multi-tenant SMTP configuration, isolation, encryption, and access email delivery."""

import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.main import app
from backend.database.db import get_db
from backend.database.models import (
    AuditLog,
    Base,
    NodeGroup,
    Organization,
    SmtpConfig,
    SystemSettings,
    Team,
    TeamMember,
    User,
    UserGroupPermission,
)
from backend.core.auth_manager import AuthManager
from backend.services.email_service import decrypt_smtp_password, encrypt_smtp_password


class TestEmailAndSmtp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.db_path = os.path.join(cls.temp_dir.name, "test_email.db")
        cls.engine = create_engine(
            f"sqlite:///{cls.db_path}",
            connect_args={"check_same_thread": False},
        )
        cls.TestingSessionLocal = sessionmaker(
            autocommit=False, autoflush=False, bind=cls.engine
        )
        Base.metadata.create_all(bind=cls.engine)

        def override_get_db():
            db = cls.TestingSessionLocal()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = override_get_db
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        app.dependency_overrides.clear()
        cls.temp_dir.cleanup()

    def setUp(self):
        db = self.TestingSessionLocal()
        db.query(AuditLog).delete()
        db.query(SmtpConfig).delete()
        db.query(TeamMember).delete()
        db.query(Team).delete()
        db.query(UserGroupPermission).delete()
        db.query(User).delete()
        db.query(NodeGroup).delete()
        db.query(Organization).delete()
        db.query(SystemSettings).delete()

        self.org_a = Organization(name="Tenant Alpha", slug="alpha")
        self.org_b = Organization(name="Tenant Beta", slug="beta")
        db.add_all([self.org_a, self.org_b])
        db.flush()

        self.owner = User(
            username="rootowner",
            email="owner@cloudhub.test",
            password_hash=AuthManager.hash_password("OwnerPass123!"),
            role="superadmin",
            org_id=None,
        )
        self.admin_a = User(
            username="admin_alpha",
            email="admin@alpha.test",
            password_hash=AuthManager.hash_password("AlphaAdmin123!"),
            role="org_admin",
            org_id=self.org_a.id,
        )
        self.admin_b = User(
            username="admin_beta",
            email="admin@beta.test",
            password_hash=AuthManager.hash_password("BetaAdmin123!"),
            role="org_admin",
            org_id=self.org_b.id,
        )
        self.op_a = User(
            username="alpha_op1",
            email="op1@alpha.test",
            password_hash=AuthManager.hash_password("OpPass123!"),
            role="group_operator",
            org_id=self.org_a.id,
            all_groups_access=True,
        )
        db.add_all([self.owner, self.admin_a, self.admin_b, self.op_a])
        db.commit()

        self.org_a_id = self.org_a.id
        self.org_b_id = self.org_b.id
        self.admin_a_id = self.admin_a.id
        self.op_a_id = self.op_a.id
        db.close()

    def _login(self, username: str, password: str):
        client = TestClient(app)
        res = client.post(
            "/api/hub/auth/login",
            json={"username": username, "password": password},
        )
        self.assertEqual(res.status_code, 200, res.text)
        return client

    def _configure_owner_smtp(self, client: TestClient, enabled: bool = True):
        res = client.put(
            "/api/hub/email/config",
            json={
                "scope": "owner",
                "org_id": None,
                "enabled": enabled,
                "smtp_host": "smtp.owner.example.com",
                "smtp_port": 587,
                "smtp_encryption": "tls",
                "smtp_user": "owner-auth",
                "smtp_password": "owner-secret-password",
                "sender_email": "platform@cloudhub.example.com",
                "sender_name": "CloudHub Owner",
                "test_recipient_email": "ops@cloudhub.example.com",
            },
        )
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()["config"]

    def _configure_tenant_smtp(
        self, client: TestClient, org_id: int, enabled: bool = True
    ):
        res = client.put(
            "/api/hub/email/config",
            json={
                "scope": "tenant",
                "org_id": org_id,
                "enabled": enabled,
                "smtp_host": "smtp.alpha.example.com",
                "smtp_port": 465,
                "smtp_encryption": "ssl",
                "smtp_user": "alpha-mailer",
                "smtp_password": "alpha-secret-password",
                "sender_email": "noreply@alpha.example.com",
                "sender_name": "Alpha Broadcast",
                "test_recipient_email": "noc@alpha.example.com",
            },
        )
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()["config"]

    def test_password_encryption_and_api_secret_masking(self):
        encrypted = encrypt_smtp_password("SuperSmtpSecret!99")
        self.assertTrue(encrypted.startswith("enc:v1:"))
        self.assertNotIn("SuperSmtpSecret", encrypted)
        self.assertEqual(decrypt_smtp_password(encrypted), "SuperSmtpSecret!99")

        owner_client = self._login("rootowner", "OwnerPass123!")
        cfg = self._configure_owner_smtp(owner_client, enabled=True)
        self.assertEqual(cfg["smtp_password"], "*****")
        self.assertTrue(cfg["has_password"])

        # Re-saving with masked password preserves original secret in DB
        res2 = owner_client.put(
            "/api/hub/email/config",
            json={
                "scope": "owner",
                "org_id": None,
                "enabled": True,
                "smtp_host": "smtp2.owner.example.com",
                "smtp_port": 587,
                "smtp_encryption": "tls",
                "smtp_user": "owner-auth",
                "smtp_password": "*****",
                "sender_email": "platform@cloudhub.example.com",
                "sender_name": "CloudHub Owner",
                "test_recipient_email": "ops@cloudhub.example.com",
            },
        )
        self.assertEqual(res2.status_code, 200, res2.text)

        db = self.TestingSessionLocal()
        rec = db.query(SmtpConfig).filter(SmtpConfig.scope_key == "owner").first()
        self.assertIsNotNone(rec)
        self.assertEqual(decrypt_smtp_password(rec.smtp_password_enc), "owner-secret-password")
        db.close()

    def test_strict_tenant_isolation_and_rbac(self):
        owner_client = self._login("rootowner", "OwnerPass123!")
        admin_a_client = self._login("admin_alpha", "AlphaAdmin123!")
        op_a_client = self._login("alpha_op1", "OpPass123!")

        # Configure Owner SMTP
        self._configure_owner_smtp(owner_client, enabled=True)

        # Operator cannot access any email endpoints
        self.assertEqual(op_a_client.get("/api/hub/email/config").status_code, 403)
        self.assertEqual(op_a_client.get("/api/hub/email/availability").status_code, 403)

        # Tenant Admin A has no SMTP configured yet -> Owner SMTP must NOT leak!
        avail_a = admin_a_client.get("/api/hub/email/availability")
        self.assertEqual(avail_a.status_code, 200)
        avail_json = avail_a.json()
        self.assertFalse(avail_json["owner_enabled"])
        self.assertEqual(avail_json["owner_sender"], "")
        self.assertFalse(avail_json["can_send"])
        self.assertEqual(avail_json["allowed_sources"], [])

        # Tenant Admin A cannot inspect, modify, or test Owner scope or Tenant B scope
        self.assertEqual(
            admin_a_client.put(
                "/api/hub/email/config",
                json={"scope": "owner", "enabled": True, "smtp_host": "evil.host"},
            ).status_code,
            403,
        )
        self.assertEqual(
            admin_a_client.get(f"/api/hub/email/config?org_id={self.org_b_id}").status_code,
            403,
        )
        self.assertEqual(
            admin_a_client.post(
                "/api/hub/email/test",
                json={
                    "scope": "owner",
                    "smtp_host": "smtp.owner.example.com",
                    "smtp_port": 587,
                    "smtp_encryption": "tls",
                    "test_recipient_email": "x@y.com",
                },
            ).status_code,
            403,
        )

        # Tenant Admin A cannot force mail_source='owner' on create/update/send-access
        res_block_create = admin_a_client.post(
            "/api/hub/users",
            json={
                "username": "alpha_op2",
                "password": "Password123!",
                "role": "group_operator",
                "email": "op2@alpha.test",
                "send_welcome_email": True,
                "mail_source": "owner",
            },
        )
        self.assertEqual(res_block_create.status_code, 403)

        res_block_resend = admin_a_client.post(
            f"/api/hub/users/{self.op_a_id}/send-access-email",
            json={"mail_source": "owner"},
        )
        self.assertEqual(res_block_resend.status_code, 403)

        # Tenant Admin A configures own SMTP
        cfg_a = self._configure_tenant_smtp(admin_a_client, self.org_a_id, enabled=True)
        self.assertEqual(cfg_a["scope"], "tenant")
        self.assertEqual(cfg_a["org_id"], self.org_a_id)

        avail_after = admin_a_client.get("/api/hub/email/availability").json()
        self.assertTrue(avail_after["can_send"])
        self.assertTrue(avail_after["tenant_enabled"])
        self.assertFalse(avail_after["owner_enabled"])
        self.assertEqual(avail_after["allowed_sources"], ["tenant"])

    def test_superadmin_dual_source_and_email_templates(self):
        owner_client = self._login("rootowner", "OwnerPass123!")
        self._configure_owner_smtp(owner_client, enabled=True)
        self._configure_tenant_smtp(owner_client, self.org_a_id, enabled=True)

        # Superadmin sees both Tenant and Owner options
        avail = owner_client.get(
            f"/api/hub/email/availability?org_id={self.org_a_id}"
        ).json()
        self.assertTrue(avail["can_send"])
        self.assertTrue(avail["owner_enabled"])
        self.assertTrue(avail["tenant_enabled"])
        self.assertEqual(set(avail["allowed_sources"]), {"tenant", "owner"})

        sent_messages = []

        def fake_smtp_factory(host, port, timeout=10):
            srv = MagicMock()
            srv.__enter__.return_value = srv

            def capture(msg):
                sent_messages.append((host, port, msg))

            srv.send_message.side_effect = capture
            return srv

        with patch("backend.services.email_service.smtplib.SMTP", side_effect=fake_smtp_factory), patch(
            "backend.services.email_service.smtplib.SMTP_SSL", side_effect=fake_smtp_factory
        ):
            # 1. Create Tenant Org & welcome its org_admin via Owner SMTP
            res_org = owner_client.post(
                "/api/hub/orgs",
                json={
                    "name": "Gamma Media",
                    "slug": "gamma",
                    "admin_username": "admin_gamma",
                    "admin_password": "GammaPass123!",
                    "admin_email": "boss@gamma.test",
                    "send_welcome_email": True,
                    "lang": "es",
                },
            )
            self.assertEqual(res_org.status_code, 200, res_org.text)
            notif_org = res_org.json()["email_notification"]
            self.assertTrue(notif_org["sent"])
            self.assertEqual(notif_org["source"], "owner")
            self.assertEqual(sent_messages[-1][0], "smtp.owner.example.com")
            self.assertIn("boss@gamma.test", sent_messages[-1][2]["To"])
            plain_body = sent_messages[-1][2].get_payload(0).get_payload(decode=True).decode("utf-8")
            self.assertIn("GammaPass123!", plain_body)

            # 2. Superadmin creates user in Alpha explicitly choosing Tenant SMTP
            res_user = owner_client.post(
                "/api/hub/users",
                json={
                    "username": "alpha_op3",
                    "password": "Op3Secret!",
                    "role": "group_operator",
                    "org_id": self.org_a_id,
                    "email": "op3@alpha.test",
                    "send_welcome_email": True,
                    "mail_source": "tenant",
                    "lang": "en",
                },
            )
            self.assertEqual(res_user.status_code, 200, res_user.text)
            notif_u = res_user.json()["email_notification"]
            self.assertTrue(notif_u["sent"])
            self.assertEqual(notif_u["source"], "tenant")
            self.assertEqual(sent_messages[-1][0], "smtp.alpha.example.com")
            self.assertEqual(sent_messages[-1][1], 465)

            # 3. Superadmin updates user with new password choosing Owner SMTP
            new_user_id = res_user.json()["user"]["id"]
            res_upd = owner_client.put(
                f"/api/hub/users/{new_user_id}",
                json={
                    "password": "Op3Rotated!",
                    "send_notification_email": True,
                    "mail_source": "owner",
                    "lang": "ca",
                },
            )
            self.assertEqual(res_upd.status_code, 200, res_upd.text)
            self.assertTrue(res_upd.json()["email_notification"]["sent"])
            self.assertEqual(res_upd.json()["email_notification"]["source"], "owner")
            self.assertEqual(sent_messages[-1][0], "smtp.owner.example.com")

            # 4. Resend access info endpoint
            res_resend = owner_client.post(
                f"/api/hub/users/{new_user_id}/send-access-email",
                json={"mail_source": "tenant", "lang": "es"},
            )
            self.assertEqual(res_resend.status_code, 200, res_resend.text)
            self.assertTrue(res_resend.json()["email_notification"]["sent"])
            self.assertEqual(sent_messages[-1][0], "smtp.alpha.example.com")

    def test_impersonating_org_admin_enforces_tenant_isolation(self):
        owner_client = self._login("rootowner", "OwnerPass123!")
        self._configure_owner_smtp(owner_client, enabled=True)

        # Enter impersonation as admin_alpha
        imp = owner_client.post(
            "/api/hub/auth/impersonate",
            json={"user_id": self.admin_a_id},
        )
        self.assertEqual(imp.status_code, 200, imp.text)

        # Effective user is admin_alpha -> owner SMTP MUST be invisible and blocked
        avail = owner_client.get("/api/hub/email/availability").json()
        self.assertFalse(avail["owner_enabled"])
        self.assertFalse(avail["can_send"])

        res_owner_cfg = owner_client.put(
            "/api/hub/email/config",
            json={"scope": "owner", "enabled": False, "smtp_host": "x"},
        )
        self.assertEqual(res_owner_cfg.status_code, 403)

    def test_backup_export_and_import_preserves_user_email(self):
        owner_client = self._login("rootowner", "OwnerPass123!")
        exp = owner_client.post("/api/hub/backup/export", json={"scope": "full"})
        self.assertEqual(exp.status_code, 200, exp.text)
        payload = exp.json()

        users = payload["sections"]["users"]
        op_entry = next((u for u in users if u["username"] == "alpha_op1"), None)
        self.assertIsNotNone(op_entry)
        self.assertEqual(op_entry["email"], "op1@alpha.test")

        # Wipe alpha_op1 email in DB and restore backup
        db = self.TestingSessionLocal()
        row = db.query(User).filter(User.id == self.op_a_id).first()
        row.email = None
        db.commit()
        db.close()

        rst = owner_client.post("/api/hub/backup/import", json=payload)
        self.assertEqual(rst.status_code, 200, rst.text)

        db = self.TestingSessionLocal()
        restored = db.query(User).filter(User.id == self.op_a_id).first()
        self.assertEqual(restored.email, "op1@alpha.test")
        db.close()


if __name__ == "__main__":
    unittest.main()
