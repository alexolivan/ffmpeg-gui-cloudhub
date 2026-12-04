"""Tests for hierarchical user impersonation, proxy attribution, and audit trail."""

import os
import tempfile
import unittest
from unittest.mock import patch, MagicMock
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.core.auth_manager import AuthManager, IMPERSONATION_COOKIE_NAME
from backend.database.db import get_db
from backend.database.models import (
    AuditLog,
    Base,
    EnrolledNode,
    NodeGroup,
    Organization,
    Team,
    TeamMember,
    User,
    UserGroupPermission,
)
from backend.main import app


class TestUserImpersonation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.db_path = os.path.join(cls.temp_dir.name, "test_impersonation.db")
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

        cls._orig_get_db = app.dependency_overrides.get(get_db)
        app.dependency_overrides[get_db] = override_get_db

        db = cls.TestingSessionLocal()
        try:
            cls.org1 = Organization(name="Org One", slug="org-one")
            cls.org2 = Organization(name="Org Two", slug="org-two")
            db.add_all([cls.org1, cls.org2])
            db.flush()

            cls.g1a = NodeGroup(org_id=cls.org1.id, name="Group 1A")
            cls.g1b = NodeGroup(org_id=cls.org1.id, name="Group 1B")
            db.add_all([cls.g1a, cls.g1b])
            db.flush()

            cls.superadmin = User(
                username="super_root",
                password_hash=AuthManager.hash_password("pass123"),
                role="superadmin",
                org_id=None,
            )
            cls.superadmin2 = User(
                username="super_peer",
                password_hash=AuthManager.hash_password("pass123"),
                role="superadmin",
                org_id=None,
            )
            cls.org1_admin = User(
                username="admin_org1",
                password_hash=AuthManager.hash_password("pass123"),
                role="org_admin",
                org_id=cls.org1.id,
            )
            cls.org1_admin2 = User(
                username="admin2_org1",
                password_hash=AuthManager.hash_password("pass123"),
                role="org_admin",
                org_id=cls.org1.id,
            )
            cls.org1_op = User(
                username="op_org1",
                password_hash=AuthManager.hash_password("pass123"),
                role="group_operator",
                org_id=cls.org1.id,
                all_groups_access=False,
                include_ungrouped=False,
            )
            cls.org2_op = User(
                username="op_org2",
                password_hash=AuthManager.hash_password("pass123"),
                role="group_operator",
                org_id=cls.org2.id,
                all_groups_access=True,
                include_ungrouped=True,
            )
            db.add_all([cls.superadmin, cls.superadmin2, cls.org1_admin, cls.org1_admin2, cls.org1_op, cls.org2_op])
            db.flush()

            db.add(UserGroupPermission(user_id=cls.org1_op.id, group_id=cls.g1a.id))

            cls.team1 = Team(
                org_id=cls.org1.id,
                name="Audio Viewers",
                is_default_template=True,
                default_claims_json='{"dashboard":"monitor","hardware":"none","media":"none","settings":"none","forge":"none","processes":{"default":"monitor","by_type":{},"services":{},"tasks":{}}}',
            )
            db.add(cls.team1)
            db.flush()
            db.add(TeamMember(team_id=cls.team1.id, user_id=cls.org1_op.id))

            cls.node1a = EnrolledNode(
                node_id="node_imp_1a",
                name="Studio 1A",
                org_id=cls.org1.id,
                group_id=cls.g1a.id,
                tunnel_secret="secret_1a",
            )
            cls.node1b = EnrolledNode(
                node_id="node_imp_1b",
                name="Studio 1B",
                org_id=cls.org1.id,
                group_id=cls.g1b.id,
                tunnel_secret="secret_1b",
            )
            db.add_all([cls.node1a, cls.node1b])
            db.commit()

            cls.super_id = cls.superadmin.id
            cls.super2_id = cls.superadmin2.id
            cls.org1_admin_id = cls.org1_admin.id
            cls.org1_admin2_id = cls.org1_admin2.id
            cls.org1_op_id = cls.org1_op.id
            cls.org2_op_id = cls.org2_op.id
        finally:
            db.close()

    @classmethod
    def tearDownClass(cls):
        if cls._orig_get_db is not None:
            app.dependency_overrides[get_db] = cls._orig_get_db
        else:
            app.dependency_overrides.pop(get_db, None)
        cls.engine.dispose()
        cls.temp_dir.cleanup()

    def _client_for(self, username: str) -> TestClient:
        client = TestClient(app)
        res = client.post("/api/hub/auth/login", json={"username": username, "password": "pass123"})
        self.assertEqual(res.status_code, 200)
        return client

    def test_hierarchy_enforcement_and_candidate_scoping(self):
        # 1. group_operator cannot view candidates or start impersonation
        op_client = self._client_for("op_org1")
        self.assertEqual(op_client.get("/api/hub/auth/impersonate/candidates").status_code, 403)
        self.assertEqual(
            op_client.post("/api/hub/auth/impersonate", json={"user_id": self.org1_admin_id}).status_code,
            403,
        )

        # 2. org_admin only sees same-org operators and cannot impersonate peer org_admin, superadmin, self, or cross-tenant operator
        adm_client = self._client_for("admin_org1")
        cand_res = adm_client.get("/api/hub/auth/impersonate/candidates")
        self.assertEqual(cand_res.status_code, 200)
        self.assertEqual([c["username"] for c in cand_res.json()], ["op_org1"])

        for forbidden_id in (self.org1_admin_id, self.org1_admin2_id, self.super_id, self.org2_op_id):
            r = adm_client.post("/api/hub/auth/impersonate", json={"user_id": forbidden_id})
            self.assertEqual(r.status_code, 403, f"org_admin must not impersonate user {forbidden_id}")

        # 3. superadmin can impersonate org_admin & operators, never another superadmin or self
        sup_client = self._client_for("super_root")
        sup_cands = sup_client.get("/api/hub/auth/impersonate/candidates").json()
        sup_names = {c["username"] for c in sup_cands}
        self.assertIn("admin_org1", sup_names)
        self.assertIn("op_org1", sup_names)
        self.assertIn("op_org2", sup_names)
        self.assertNotIn("super_peer", sup_names)

        self.assertEqual(
            sup_client.post("/api/hub/auth/impersonate", json={"user_id": self.super2_id}).status_code,
            403,
        )
        self.assertEqual(
            sup_client.post("/api/hub/auth/impersonate", json={"user_id": self.super_id}).status_code,
            403,
        )

    def test_impersonation_flow_node_scoping_proxy_claims_and_audit_trail(self):
        sup_client = self._client_for("super_root")

        # Start impersonating restricted op_org1
        start_res = sup_client.post("/api/hub/auth/impersonate", json={"user_id": self.org1_op_id})
        self.assertEqual(start_res.status_code, 200)
        self.assertTrue(start_res.json()["impersonating"])
        self.assertIn(IMPERSONATION_COOKIE_NAME, start_res.cookies)

        # /me reflects effective target user + actor metadata
        me_res = sup_client.get("/api/hub/auth/me")
        self.assertEqual(me_res.status_code, 200)
        me_data = me_res.json()
        self.assertEqual(me_data["username"], "op_org1")
        self.assertEqual(me_data["role"], "group_operator")
        self.assertTrue(me_data["impersonation"]["active"])
        self.assertEqual(me_data["impersonation"]["actor"]["username"], "super_root")

        # Candidate list remains accessible using real_user even while impersonating operator!
        cand_res = sup_client.get("/api/hub/auth/impersonate/candidates")
        self.assertEqual(cand_res.status_code, 200)
        self.assertGreaterEqual(len(cand_res.json()), 3)

        # Password change must be blocked while impersonating
        pw_res = sup_client.post(
            "/api/hub/auth/change-password",
            json={"old_password": "pass123", "new_password": "newpass456"},
        )
        self.assertEqual(pw_res.status_code, 403)

        # Fleet nodes are filtered to op_org1's permitted group (node_imp_1a only)
        nodes_res = sup_client.get("/api/hub/nodes")
        self.assertEqual(nodes_res.status_code, 200)
        node_ids = [n["node_id"] for n in nodes_res.json()]
        self.assertEqual(node_ids, ["node_imp_1a"])

        # Accessing node_imp_1b SSO URL is forbidden (403) under op_org1 scope
        forbidden_sso = sup_client.get("/api/hub/nodes/node_imp_1b/sso-url")
        self.assertEqual(forbidden_sso.status_code, 403)

        # Accessing permitted node_imp_1a embeds composite actor username into sso_assertion
        ok_sso = sup_client.get("/api/hub/nodes/node_imp_1a/sso-url")
        self.assertEqual(ok_sso.status_code, 200)
        parsed = urlparse(ok_sso.json()["sso_path"])
        assertion = parse_qs(parsed.query)["sso_assertion"][0]
        parts = assertion.split(":")
        self.assertEqual(len(parts), 5)
        self.assertEqual(parts[1], "super_root (as op_org1)")

        # Reverse proxy HTTP call compiles op_org1 claims and forwards composite username
        captured = {}

        async def fake_forward_http_stream(**kwargs):
            captured.update(kwargs)
            return 200, [["content-type", "application/json"]], False, b'{"ok":true}'

        with patch("backend.core.reverse_proxy.SessionLocal", self.TestingSessionLocal), patch(
            "backend.core.reverse_proxy.tunnel_server.forward_http_stream",
            side_effect=fake_forward_http_stream,
        ), patch("backend.core.reverse_proxy._node_lacks_authz_support", return_value=False):
            proxy_res = sup_client.get("/proxy/node_imp_1a/api/processes")
            self.assertEqual(proxy_res.status_code, 200)

        self.assertIn("authz_assertion", captured)
        decoded_claims = AuthManager.verify_authz_assertion(
            captured["authz_assertion"], "secret_1a", expected_node_id="node_imp_1a"
        )
        self.assertIsNotNone(decoded_claims)
        self.assertEqual(decoded_claims["user"], "super_root (as op_org1)")
        self.assertEqual(decoded_claims["scopes"]["processes"]["default"], "monitor")

        # Target password reset immediately invalidates impersonation cookie on next request
        db = self.TestingSessionLocal()
        try:
            target_obj = db.query(User).filter(User.id == self.org1_op_id).first()
            old_hash = target_obj.password_hash
            target_obj.password_hash = AuthManager.hash_password("rotated_secret")
            db.commit()
            me_after_pw_reset = sup_client.get("/api/hub/auth/me").json()
            self.assertEqual(me_after_pw_reset["username"], "super_root")
            self.assertFalse(me_after_pw_reset["impersonation"]["active"])
            target_obj.password_hash = old_hash
            db.commit()
        finally:
            db.close()

        # Re-start and explicitly stop impersonation -> clears cookie and writes IMPERSONATION_STOP
        sup_client.post("/api/hub/auth/impersonate", json={"user_id": self.org1_op_id})
        stop_res = sup_client.post("/api/hub/auth/impersonate", json={"user_id": None})
        self.assertEqual(stop_res.status_code, 200)
        self.assertFalse(stop_res.json()["impersonating"])

        db = self.TestingSessionLocal()
        try:
            actions = [
                (r.action, r.username)
                for r in db.query(AuditLog).order_by(AuditLog.id.asc()).all()
            ]
            self.assertIn(("IMPERSONATION_START", "super_root"), actions)
            self.assertIn(("IMPERSONATION_STOP", "super_root"), actions)
            self.assertIn(("NODE_SESSION_START", "super_root (as op_org1)"), actions)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
