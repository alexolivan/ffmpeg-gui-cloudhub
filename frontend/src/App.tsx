import React, { useState, useEffect, useRef } from 'react';
import type { User, Organization, ImpersonationCandidate } from './types/hub';
import { Sidebar } from './components/Sidebar';
import { ImpersonationBanner } from './components/ImpersonationBanner';
import { LoginView } from './components/views/LoginView';
import { FleetView } from './components/views/FleetView';
import { AuditLogsView } from './components/views/AuditLogsView';
import { SettingsView } from './components/views/SettingsView';

export const App: React.FC = () => {
  const [currentUser, setCurrentUser] = useState<User | null>(null);
  const [activeView, setActiveView] = useState<string>('fleet');
  const [selectedOrgId, setSelectedOrgId] = useState<number | null>(null);
  const preImpersonateOrgIdRef = useRef<number | null>(null);
  const [organizations, setOrganizations] = useState<Organization[]>([]);
  const [impersonationCandidates, setImpersonationCandidates] = useState<ImpersonationCandidate[]>([]);
  const [isSwitchingImpersonation, setIsSwitchingImpersonation] = useState(false);
  const [hubSettings, setHubSettings] = useState<Record<string, any>>({});
  const [publicBranding, setPublicBranding] = useState<{
    login_logo_text?: string;
    login_logo_url?: string;
    hub_name?: string;
  }>({});
  const [isLoadingAuth, setIsLoadingAuth] = useState(true);

  const fetchPublicBranding = async () => {
    try {
      const res = await fetch('/api/hub/public-branding');
      if (res.ok) {
        const data = await res.json();
        setPublicBranding(data);
        if (data.login_logo_url) {
          let link: HTMLLinkElement | null = document.querySelector("link[rel*='icon']");
          if (!link) {
            link = document.createElement('link');
            link.rel = 'icon';
            document.head.appendChild(link);
          }
          link.href = data.login_logo_url;
        }
      }
    } catch {
      // Non-blocking
    }
  };

  const [theme, setTheme] = useState<string>(() => {
    return localStorage.getItem('cloudhub_theme') || 'studio-dark';
  });

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    localStorage.setItem('cloudhub_theme', theme);
  }, [theme]);

  const checkAuth = async () => {
    const token = localStorage.getItem('cloudhub_token');
    if (!token) {
      setCurrentUser(null);
      setIsLoadingAuth(false);
      return;
    }

    try {
      const res = await fetch('/api/hub/auth/me', {
        headers: { Authorization: `Bearer ${token}` },
        credentials: 'include',
      });
      if (res.ok) {
        const user = await res.json();
        setCurrentUser(user);
      } else {
        localStorage.removeItem('cloudhub_token');
        setCurrentUser(null);
      }
    } catch {
      setCurrentUser(null);
    } finally {
      setIsLoadingAuth(false);
    }
  };

  const fetchAppData = async (user?: User | null) => {
    try {
      const orgsRes = await fetch('/api/hub/orgs', { credentials: 'include' });
      if (orgsRes.ok) {
        const orgsList: Organization[] = await orgsRes.json();
        setOrganizations(orgsList);
        if (selectedOrgId !== null && !orgsList.some((o) => o.id === selectedOrgId)) {
          setSelectedOrgId(null);
        }
      }
    } catch {
      // Non-blocking
    }

    const effectiveRole = user?.role || currentUser?.role;
    const realActorRole =
      user?.impersonation?.actor?.role ||
      currentUser?.impersonation?.actor?.role ||
      effectiveRole;

    if (effectiveRole === 'superadmin') {
      try {
        const setRes = await fetch('/api/hub/settings', { credentials: 'include' });
        if (setRes.ok) {
          setHubSettings(await setRes.json());
        }
      } catch {
        // Non-blocking
      }
    }

    if (realActorRole === 'superadmin' || realActorRole === 'org_admin' || realActorRole === 'tenant_admin') {
      try {
        const candRes = await fetch('/api/hub/auth/impersonate/candidates', { credentials: 'include' });
        if (candRes.ok) {
          setImpersonationCandidates(await candRes.json());
        }
      } catch {
        // Non-blocking
      }
    } else {
      setImpersonationCandidates([]);
    }
  };

  useEffect(() => {
    fetchPublicBranding();
    checkAuth();
  }, []);

  useEffect(() => {
    if (currentUser) {
      fetchAppData(currentUser);
      if (currentUser.org_id) {
        setSelectedOrgId(currentUser.org_id);
      }
    }
  }, [currentUser]);

  const handleLogout = async () => {
    try {
      if (typeof BroadcastChannel !== 'undefined') {
        const authChannel = new BroadcastChannel('cloudhub_auth');
        authChannel.postMessage({ type: 'LOGOUT' });
        authChannel.close();
      }
      localStorage.setItem('cloudhub_logout_event', Date.now().toString());
    } catch (e) {}

    try {
      await fetch('/api/hub/auth/logout', { method: 'POST', credentials: 'include' });
    } finally {
      localStorage.removeItem('cloudhub_token');
      localStorage.removeItem('cloudhub_logout_event');
      localStorage.removeItem('cloudhub_impersonation_event');
      setCurrentUser(null);
      setImpersonationCandidates([]);
      setActiveView('fleet');
      setSelectedOrgId(null);
      preImpersonateOrgIdRef.current = null;
    }
  };

  const broadcastImpersonationChange = () => {
    try {
      if (typeof BroadcastChannel !== 'undefined') {
        const authChannel = new BroadcastChannel('cloudhub_auth');
        authChannel.postMessage({ type: 'IMPERSONATION_CHANGED' });
        authChannel.close();
      }
      localStorage.setItem('cloudhub_impersonation_event', Date.now().toString());
    } catch {}
  };

  const handleImpersonate = async (targetUserId: number | null) => {
    if (!currentUser || isSwitchingImpersonation) return;
    setIsSwitchingImpersonation(true);
    const wasImpersonating = Boolean(currentUser.impersonation?.active);
    if (!wasImpersonating && targetUserId !== null) {
      preImpersonateOrgIdRef.current = selectedOrgId;
    }

    try {
      const token = localStorage.getItem('cloudhub_token');
      const res = await fetch('/api/hub/auth/impersonate', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        credentials: 'include',
        body: JSON.stringify({ user_id: targetUserId }),
      });

      if (res.ok) {
        broadcastImpersonationChange();
        if (targetUserId === null) {
          setSelectedOrgId(preImpersonateOrgIdRef.current);
          preImpersonateOrgIdRef.current = null;
        }
        await checkAuth();
        if (targetUserId !== null) {
          const targetCand = impersonationCandidates.find((c) => c.id === targetUserId);
          if (targetCand?.role === 'group_operator' && activeView === 'audit') {
            setActiveView('fleet');
          }
        }
      }
    } catch {
      // Non-blocking
    } finally {
      setIsSwitchingImpersonation(false);
    }
  };

  if (isLoadingAuth) {
    return (
      <div className="min-h-screen flex items-center justify-center text-xs text-[var(--text-secondary)] font-mono bg-[var(--bg-dark)]">
        Loading CloudHub...
      </div>
    );
  }

  if (!currentUser) {
    return (
      <LoginView
        onLoginSuccess={(user) => {
          setCurrentUser(user);
          setActiveView('fleet');
          fetchAppData(user);
        }}
        currentTheme={theme}
        onThemeChange={setTheme}
        branding={publicBranding}
      />
    );
  }

  const viewIdentityKey = `${currentUser.id}-${currentUser.impersonation?.active ? 'imp' : 'real'}`;

  return (
    <div className="flex flex-col h-screen overflow-hidden bg-[var(--bg-dark)] text-[var(--text-primary)] transition-colors duration-300">
      <ImpersonationBanner
        currentUser={currentUser}
        candidates={impersonationCandidates}
        isSwitching={isSwitchingImpersonation}
        onSelectUser={(uid) => handleImpersonate(uid)}
        onStopImpersonation={() => handleImpersonate(null)}
      />

      <div className="flex flex-1 min-h-0 overflow-hidden">
        {/* ── Left Lateral Sidebar ── */}
        <Sidebar
          activeView={activeView}
          onViewChange={(v) => {
            if (v === 'audit' && (currentUser.role === 'operator' || currentUser.role === 'group_operator')) {
              setActiveView('fleet');
            } else {
              setActiveView(v);
            }
          }}
          currentUser={currentUser}
          onLogout={handleLogout}
          hubName={hubSettings?.hub_name || publicBranding?.hub_name || 'ffmpeg-gui CloudHub'}
          logoText={hubSettings?.login_logo_text || publicBranding?.login_logo_text || 'CH'}
          logoPath={hubSettings?.login_logo_url || publicBranding?.login_logo_url || undefined}
          organizations={organizations}
          selectedOrgId={selectedOrgId}
          onSelectOrg={setSelectedOrgId}
          impersonationCandidates={impersonationCandidates}
          onImpersonate={(uid) => handleImpersonate(uid)}
          isSwitchingImpersonation={isSwitchingImpersonation}
        />

        {/* ── Main Canvas (Parity with ffmpeg-gui: No global topbar, full horizontal canvas) ── */}
        <main className="flex-1 overflow-y-auto px-5 py-3.5 lg:px-6 lg:py-4">
          {activeView === 'fleet' && (
            <FleetView key={viewIdentityKey} currentUser={currentUser} selectedOrgId={selectedOrgId} />
          )}

          {activeView === 'audit' &&
            (currentUser.role === 'superadmin' ||
              currentUser.role === 'org_admin' ||
              currentUser.role === 'tenant_admin') && (
              <AuditLogsView key={viewIdentityKey} currentUser={currentUser} selectedOrgId={selectedOrgId} />
            )}

          {activeView === 'settings' && (
            <SettingsView
              key={viewIdentityKey}
              currentUser={currentUser}
              selectedOrgId={selectedOrgId}
              currentTheme={theme}
              onThemeChange={setTheme}
              onSettingsUpdated={() => fetchAppData()}
              onUserUpdated={checkAuth}
            />
          )}
        </main>
      </div>
    </div>
  );
};

export default App;
