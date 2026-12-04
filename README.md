# ffmpeg-gui-cloudhub

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Version: 1.7.0](https://img.shields.io/badge/version-1.7.0-blue.svg)](https://github.com/alexolivan/ffmpeg-gui-cloudhub)
[![Python: 3.10+](https://img.shields.io/badge/Python-3.10%2B-green.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688.svg)](https://fastapi.tiangolo.com)
[![React: 19](https://img.shields.io/badge/React-19.0-61dafb.svg)](https://react.dev)

A multi-tenant reverse tunnel bastion, fleet directory, and centralized telemetry control plane for [ffmpeg-gui](https://github.com/alexolivan/ffmpeg-gui) appliances.

![Multi-Tenant Fleet Directory & Telemetry](docs/assets/screenshot1.png)

---

## Overview

In professional broadcast, live production, and remote transmission environments, `ffmpeg-gui` appliances often run behind cellular 4G/5G uplinks, Carrier-Grade NAT (CGNAT), corporate firewalls, or isolated venue networks. In such topologies, exposing inbound ports or maintaining complex site-to-site VPN meshes is often impractical or forbidden.

`ffmpeg-gui-cloudhub` solves this problem by acting as a lightweight, zero-knowledge reverse tunnel bastion:
- **Outbound-only connection**: Edge appliances establish a persistent, multiplexed WebSocket connection out to CloudHub over standard HTTPS/WSS (`443/tcp`).
- **Zero inbound ports**: The edge machine requires zero port forwarding, zero static public IPs, and zero firewall modifications.
- **One-click native dashboard access**: Operators monitor the entire fleet from a single directory and open any remote appliance's native Web UI in an isolated browser tab with a single click.
- **Zero-knowledge security**: CloudHub never receives, stores, or handles the local administrator passwords of edge nodes.

---

## Core Capabilities

### 🌐 1. Outbound Reverse Tunnels & Firewall Traversal
- **Outbound-Only Multiplexing**: Edge appliances initiate and maintain persistent WebSocket connections (`/api/edge/tunnel`) over TLS.
- **Resilient Reconnection**: Built-in exponential backoff, keepalive pings, dual handshake authentication (supporting HTTP request headers and URL query parameter fallbacks for compatibility across CDNs and reverse proxies), and stale superseded-socket guards preventing race conditions during rapid WAN failovers.
- **Chunked HTTP & In-Memory Streaming**: Supports both chunked HTTP streaming (`http_resp_start`/`http_resp_chunk`/`http_resp_end`/`http_req_cancel`) and buffered dispatching over the reverse tunnel for live Icecast audio mountpoints (`audio/*`, `application/ogg`), MJPEG multipart video previews, and CSS/HTML proxy URL rewriting under `/proxy/{node_id}/`.

### 🔑 2. Zero-Knowledge Ephemeral SSO & Tab Isolation
- **Short-Lived Signed Assertions**: Single Sign-On relies on ephemeral HMAC-SHA256 tokens (60-second validity window) signed with the edge appliance's unique tunnel secret.
- **Local Edge Validation**: The edge node verifies the cryptographic signature locally and issues an isolated, session-scoped token directly in memory.
- **Single-Domain Multi-Tab Isolation**: Distinct cookie namespacing and path rewrites allow operators to open multiple remote appliances side-by-side in separate browser tabs without session collisions.

### 📊 3. Real-Time Fleet Vitality & Telemetry
- **Continuous Vitality Stream**: Connected edge appliances stream CPU, RAM, disk usage, uptime, service statuses (running vs. error), and active versions every 5 seconds.
- **Visual Health Indicators**: Instant classification into `Online`, `Degraded` (high system load or service errors), or `Offline` states.
- **Upstream Version Intelligence**: Automatically checks GitHub releases to alert operators when firmware or software updates are available for enrolled appliances.

![Centralized Audit Trail & Governance](docs/assets/screenshot2.png)

### 📋 4. Centralized Audit Logging & PDF Reports
- **Complete Operational Traceability**: Centralizes security and lifecycle events across CloudHub and connected edge appliances (login successes/failures, user and RBAC team/permission changes like `CREATE_TEAM`/`UPDATE_TEAM`/`UPDATE_NODE_PERMISSIONS`, appliance enrollments, configuration backups, edge session launches, and tunnel `NODE_ONLINE`/`NODE_OFFLINE` events with remote IP and session duration scoped to `superadmin` and each tenant's `org_admin`).
- **Granular Multi-Filter Console**: Search and filter records by actor, appliance, origin, action category, or date range.
- **Compliance PDF Reports**: Generates formal, branded audit log export reports (via ReportLab) with platform logo/monogram headers, filter summaries, and chronological event logs.

### 🏢 5. Multi-Tenant Governance & Hierarchical RBAC
- **Three Governance Tiers**:
  - **Platform Superadmin (Owner)**: Full platform ownership, tenant lifecycle, global fleet directory or tenant-filtered view, platform branding, and network/SSL settings.
  - **Tenant Administrator**: Scoped control over their assigned organization's branding (display name & logo, read-only slug), users, appliances, RBAC teams, and logical groups.
  - **Group Operator**: Restricted to assigned appliance scope (all tenant appliances, specific groups, and/or ungrouped appliances) with personal Settings access only (language, theme, and own password), and zero access to administrative settings or audit logs.
- **RBAC Teams & Fine-Grained Node Authorization Claims**: Define reusable team capability templates (with an automatic conservative `Default Operators` template per tenant) and per-appliance overrides for teams or individual operators (`none`, `monitor`, `operate`, `manage`, `admin`) across domains, service/task types, and individual services/tasks. Includes live appliance service/task catalog inspection, reactive `Auto-Monitor` dependency evaluation, orphaned rule cleanup, end-to-end HMAC-SHA256 `authz_assertion` enforcement, and compatibility guards (`HTTP 426` / `WS 4003`) for restricted operators accessing nodes running `ffmpeg-gui < 2.68.0`.
- **UNIX-Style Seed Prefixes**: Tenant seeds (`slug`) provide strict namespace separation (`[slug]_operator`), preventing cross-tenant username collisions while allowing intuitive, familiar naming.
- **Cascade Renaming**: Superadmin changes to a tenant seed automatically propagate to associated user logins with collision validation.
- **Hierarchical User Impersonation ("View As") (`v1.6.0`)**: Allows `superadmin` and `org_admin` administrators to preview the exact CloudHub view and proxied `ffmpeg-gui` permissions of subordinate users without logging out, while preserving unambiguous forensic attribution (`<actor> (as <target>)`) in CloudHub audit logs and edge assertions.
- **Multi-Tenant Email & SMTP Delivery (`v1.7.0`)**: Dedicated **Settings → Email & SMTP** tab with Fernet-encrypted credentials at rest, strict isolation between the Platform Owner SMTP and each Tenant's own SMTP server, and optional onboarding/credential/access email delivery in Tenant and User provisioning flows (Superadmins can choose between Platform Owner SMTP and the Tenant's SMTP server).

![RBAC Teams & Capability Templates](docs/assets/screenshot3f.png)

![Per-Appliance Permissions & Service Overrides](docs/assets/screenshot4.png)

![General Settings, Themes & White-Label Branding](docs/assets/screenshot3a.png)

<details>
<summary>More Screenshots: Settings Tabs, Team Policy Editor &amp; All 5 Themes</summary>

#### Network &amp; SSL/TLS (`Cyberpunk Neon`)
![Network & SSL/TLS Settings](docs/assets/screenshot3b.png)

#### Tenants &amp; Organizations (`Cyberpunk Neon`)
![Tenants & Organizations](docs/assets/screenshot3c.png)

#### Appliance Groups (`Nordic Frost`)
![Appliance Groups](docs/assets/screenshot3d.png)

#### Users &amp; RBAC (`Nordic Frost`)
![Users & RBAC](docs/assets/screenshot3e.png)

#### Team Policy Editor (`Broadcast Light`)
![Edit Team Policy Modal](docs/assets/screenshot3g.png)

#### Backup &amp; Restore (`Warm Paper`)
![Backup & Restore](docs/assets/screenshot3h.png)

</details>

### 🎨 6. White-Label Branding, 5 Themes & Multi-Language
- **Custom Visual Branding**: Upload custom logo images (PNG, SVG, JPG, WebP) or set custom monogram badges for the platform and individual tenants.
- **5 Adaptive Themes**: Full theme parity with `ffmpeg-gui`, supporting `Studio Dark`, `Cyberpunk Neon`, `Nordic Frost`, `Broadcast Light`, and `Warm Paper`.
- **Full Internationalization (i18n)**: Seamless language switching between English, Spanish (`Español`), and Catalan (`Català`).

### 💾 7. Backup, Disaster Recovery & Rescue CLI
- **Scoped Backups**: Export full system configurations or tenant-specific snapshots for migration or disaster recovery.
- **Offline Rescue CLI**: Dedicated binary (`bin/ffmpeg-gui-cloudhub-admin`) to reset administrator credentials, clear rate-limiting lockouts, or inspect system state directly from the server shell.

---

## Architecture

```
                    ┌─────────────────────────────────────────┐
                    │          ffmpeg-gui-cloudhub            │
                    │   (Reverse Tunnel Bastion / Directory)  │
                    │       Single Domain / Let's Encrypt     │
                    └───────────────▲─────────────────────────┘
                                    │
                   Multiplexed WSS  │  Outbound Only (Port 443)
                   Reverse Tunnel   │  Zero Port Forwarding
                                    │
       ┌────────────────────────────┼────────────────────────────┐
       │ Behind CGNAT / 4G / NAT    │ Behind Corporate Firewall  │ Behind Local NAT
       ▼                            ▼                            ▼
  ┌──────────────────┐         ┌──────────────────┐         ┌──────────────────┐
  │  ffmpeg-gui node │         │  ffmpeg-gui node │         │  ffmpeg-gui node │
  │   (Master Master)│         │   (Transmitter)  │         │   (Mobile OB Van)│
  └──────────────────┘         └──────────────────┘         └──────────────────┘
```

---

## Quickstart

### Server Prerequisites
- **Operating System:** Debian 12 (Bookworm) or Ubuntu 22.04 / 24.04 LTS
- **Python:** 3.10+
- **Node.js:** 18+ and `npm`
- **Network:** Inbound port `443/tcp` (HTTPS/WSS) and `80/tcp` (HTTP/ACME challenges)

### Automated Installation
```bash
git clone https://github.com/alexolivan/ffmpeg-gui-cloudhub.git
cd ffmpeg-gui-cloudhub
./install.sh -y
```

For complete step-by-step instructions, Nginx reverse proxy configuration, systemd service management, and SSL setup, refer to the [Installation Guide](INSTALL.md).

---

## Appliance Pairing Ceremony

1. In the CloudHub Web UI, navigate to **Fleet** and click **Enroll Appliance**.
2. Select the target tenant and optional group, then click **Generate Token**.
3. On the edge appliance terminal, run the generated command:
   ```bash
   ./bin/ffmpeg-gui-admin enroll-cloudhub https://hub.example.com <ENROLLMENT_TOKEN>
   ```
4. The appliance pairs instantly, stores credentials in its local database, and establishes the persistent reverse tunnel.

---

## Admin Rescue CLI

An emergency offline CLI is provided for server administrators:

```bash
# Show version and system status
./bin/ffmpeg-gui-cloudhub-admin show-version

# Reset superadmin password
./bin/ffmpeg-gui-cloudhub-admin reset-admin-password --user admin --password "NewSecurePassword123"

# Create a new emergency superadmin account
./bin/ffmpeg-gui-cloudhub-admin create-superadmin --user rescue_admin --password "EmergencySecret456"

# Clear IP lockouts from failed login attempts
./bin/ffmpeg-gui-cloudhub-admin unlock-ips
```

---

## Running the Test Suite

CloudHub includes an automated test suite covering API endpoints, reverse tunnel multiplexing, RBAC policies, and audit logging:

```bash
PYTHONPATH=. python3 -m unittest discover -s backend/tests
```

Build the frontend production bundle (use `npm run build:prod` for low-RAM hosts, as invoked by `install.sh` and `update.sh`):
```bash
cd frontend && npm run build
# Or skip tsc type-checking on memory-constrained VPS updates:
cd frontend && npm run build:prod
```

---

## License & Third-Party Credits

- `ffmpeg-gui-cloudhub` is licensed under the [MIT License](LICENSE).
- **DSEG Font Family** (used for the 14-segment virtual LCD panel) is created by [keshikan](https://www.keshikan.net) and licensed under the [SIL Open Font License 1.1](https://scripts.sil.org/OFL) (see [OFL.txt](frontend/src/assets/fonts/OFL.txt)).
