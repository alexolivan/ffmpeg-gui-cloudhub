import React, { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { Organization, SmtpConfig, User } from '../../../types/hub';
import { MailIcon } from '../../Icons';

interface EmailSmtpTabProps {
  currentUser: User;
  selectedOrgId: number | null;
}

export const EmailSmtpTab: React.FC<EmailSmtpTabProps> = ({ currentUser, selectedOrgId }) => {
  const { t, i18n } = useTranslation();
  const isSuperadmin = currentUser.role === 'superadmin';

  const [orgs, setOrgs] = useState<Organization[]>([]);
  const [targetScope, setTargetScope] = useState<'owner' | 'tenant'>(
    isSuperadmin ? 'owner' : 'tenant'
  );
  const [targetOrgId, setTargetOrgId] = useState<number | null>(
    isSuperadmin ? null : (currentUser.org_id ?? null)
  );

  const [isLoading, setIsLoading] = useState(true);
  const [isSaving, setIsSaving] = useState(false);
  const [isTesting, setIsTesting] = useState(false);

  // SMTP form state
  const [enabled, setEnabled] = useState(false);
  const [smtpHost, setSmtpHost] = useState('');
  const [smtpPort, setSmtpPort] = useState<number>(587);
  const [smtpEncryption, setSmtpEncryption] = useState<'tls' | 'ssl' | 'none'>('tls');
  const [smtpUser, setSmtpUser] = useState('');
  const [smtpPassword, setSmtpPassword] = useState('');
  const [isPasswordStored, setIsPasswordStored] = useState(false);
  const [showPassword, setShowPassword] = useState(false);
  const [showStoredHint, setShowStoredHint] = useState(false);
  const [senderEmail, setSenderEmail] = useState('');
  const [senderName, setSenderName] = useState('');
  const [testRecipientEmail, setTestRecipientEmail] = useState('');

  const [saveFeedback, setSaveFeedback] = useState<{ type: 'success' | 'error'; text: string } | null>(null);
  const [testFeedback, setTestFeedback] = useState<{ type: 'success' | 'error'; text: string } | null>(null);

  const realOrgs = useMemo(() => orgs.filter((o) => o.slug !== 'default'), [orgs]);

  // Load tenants for superadmin selector and sync initial scope with sidebar selection
  useEffect(() => {
    if (!isSuperadmin) {
      setTargetScope('tenant');
      setTargetOrgId(currentUser.org_id ?? null);
      return;
    }

    fetch('/api/hub/orgs', { credentials: 'include' })
      .then((r) => (r.ok ? r.json() : []))
      .then((loaded: Organization[]) => {
        setOrgs(loaded);
        const real = loaded.filter((o) => o.slug !== 'default');
        if (selectedOrgId && real.some((o) => o.id === selectedOrgId)) {
          setTargetScope('tenant');
          setTargetOrgId(selectedOrgId);
        } else {
          setTargetScope('owner');
          setTargetOrgId(null);
        }
      })
      .catch(() => {
        setOrgs([]);
      });
  }, [isSuperadmin, selectedOrgId, currentUser.org_id]);

  // Load SMTP configuration whenever active scope changes
  useEffect(() => {
    if (!isSuperadmin && !currentUser.org_id) {
      setIsLoading(false);
      return;
    }

    let cancelled = false;
    setIsLoading(true);
    setSaveFeedback(null);
    setTestFeedback(null);
    setShowPassword(false);
    setShowStoredHint(false);

    const url =
      targetScope === 'tenant' && targetOrgId
        ? `/api/hub/email/config?org_id=${targetOrgId}`
        : '/api/hub/email/config';

    fetch(url, { credentials: 'include' })
      .then(async (res) => {
        if (!res.ok) {
          const err = await res.json().catch(() => ({}));
          throw new Error(err.detail || 'Failed to load SMTP configuration');
        }
        return res.json() as Promise<SmtpConfig>;
      })
      .then((cfg) => {
        if (cancelled) return;
        setEnabled(Boolean(cfg.enabled));
        setSmtpHost(cfg.smtp_host || '');
        setSmtpPort(Number(cfg.smtp_port || 587));
        setSmtpEncryption((cfg.smtp_encryption || 'tls') as 'tls' | 'ssl' | 'none');
        setSmtpUser(cfg.smtp_user || '');
        const stored = cfg.smtp_password === '*****' || Boolean(cfg.has_password);
        setIsPasswordStored(stored);
        setSmtpPassword('');
        setSenderEmail(cfg.sender_email || '');
        setSenderName(cfg.sender_name || '');
        setTestRecipientEmail(cfg.test_recipient_email || '');
      })
      .catch((err: any) => {
        if (!cancelled) {
          setSaveFeedback({ type: 'error', text: err.message || 'Error loading SMTP config.' });
        }
      })
      .finally(() => {
        if (!cancelled) setIsLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [targetScope, targetOrgId, isSuperadmin, currentUser.org_id]);

  const handleEncryptionChange = (nextEnc: 'tls' | 'ssl' | 'none') => {
    setSmtpEncryption(nextEnc);
    if (nextEnc === 'ssl' && (smtpPort === 587 || smtpPort === 25)) {
      setSmtpPort(465);
    } else if (nextEnc === 'tls' && (smtpPort === 465 || smtpPort === 25)) {
      setSmtpPort(587);
    } else if (nextEnc === 'none' && (smtpPort === 587 || smtpPort === 465)) {
      setSmtpPort(25);
    }
  };

  const buildPayload = () => ({
    scope: isSuperadmin ? targetScope : 'tenant',
    org_id: isSuperadmin ? (targetScope === 'tenant' ? targetOrgId : null) : currentUser.org_id,
    enabled,
    smtp_host: smtpHost.trim(),
    smtp_port: Number(smtpPort) || 587,
    smtp_encryption: smtpEncryption,
    smtp_user: smtpUser.trim(),
    smtp_password: smtpPassword || (isPasswordStored ? '*****' : ''),
    sender_email: senderEmail.trim(),
    sender_name: senderName.trim(),
    test_recipient_email: testRecipientEmail.trim(),
  });

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setIsSaving(true);
    setSaveFeedback(null);

    try {
      const res = await fetch('/api/hub/email/config', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify(buildPayload()),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        const saved: SmtpConfig | undefined = data.config;
        if (saved) {
          setIsPasswordStored(saved.smtp_password === '*****' || Boolean(saved.has_password));
          setSmtpPassword('');
        }
        setSaveFeedback({
          type: 'success',
          text: t('settings.email.saveSuccess', 'SMTP settings saved successfully.'),
        });
      } else {
        setSaveFeedback({
          type: 'error',
          text: data.detail || t('settings.email.saveError', 'Failed to save SMTP settings.'),
        });
      }
    } catch (err: any) {
      setSaveFeedback({
        type: 'error',
        text: err.message || t('settings.email.saveError', 'Failed to save SMTP settings.'),
      });
    } finally {
      setIsSaving(false);
    }
  };

  const handleTest = async () => {
    setIsTesting(true);
    setTestFeedback(null);

    try {
      const res = await fetch('/api/hub/email/test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({
          ...buildPayload(),
          lang: i18n.language || 'en',
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        setTestFeedback({
          type: 'success',
          text: data.message || t('settings.email.testSuccess', 'Test email sent successfully.'),
        });
      } else {
        setTestFeedback({
          type: 'error',
          text: data.detail || t('settings.email.testError', 'Failed to send test email.'),
        });
      }
    } catch (err: any) {
      setTestFeedback({
        type: 'error',
        text: err.message || t('settings.email.testError', 'Failed to send test email.'),
      });
    } finally {
      setIsTesting(false);
    }
  };

  const activeScopeOrg = realOrgs.find((o) => o.id === targetOrgId);

  return (
    <div className="space-y-6 max-w-4xl">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h3 className="text-sm font-bold text-[var(--text-primary)] flex items-center gap-2">
            <MailIcon size={16} className="text-brand-lime" />
            <span>{t('settings.email.title', 'Email & SMTP Delivery')}</span>
          </h3>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            {isSuperadmin
              ? t(
                  'settings.email.subtitleOwner',
                  'Configure outgoing SMTP servers for the Platform Owner or dedicated tenant organizations.'
                )
              : t(
                  'settings.email.subtitleTenant',
                  'Configure your tenant outgoing SMTP server for onboarding and user access notifications.'
                )}
          </p>
        </div>
      </div>

      {/* Scope Bar */}
      {isSuperadmin ? (
        <div className="p-4 rounded-2xl bg-[var(--bg-card)] border border-[var(--glass-border)] space-y-2.5 shadow-sm">
          <label className="text-[10px] font-bold uppercase tracking-wider text-[var(--text-secondary)] block">
            {t('settings.email.scopeSelectorLabel', 'SMTP Configuration Scope')}
          </label>
          <select
            value={targetScope === 'owner' ? 'owner' : String(targetOrgId ?? '')}
            onChange={(e) => {
              const val = e.target.value;
              if (val === 'owner') {
                setTargetScope('owner');
                setTargetOrgId(null);
              } else {
                setTargetScope('tenant');
                setTargetOrgId(Number(val));
              }
            }}
            className="w-full bg-[var(--input-bg)] border border-[var(--glass-border)] rounded-xl px-3 py-2 text-xs text-[var(--text-primary)] focus:outline-none focus:ring-1 focus:ring-brand-lime font-mono cursor-pointer"
          >
            <option value="owner" className="bg-[var(--bg-card)] text-[var(--text-primary)]">
              🛡️ {t('settings.email.ownerScopeOption', 'Platform Owner SMTP (Global · Superadmin Exclusive)')}
            </option>
            {realOrgs.map((org) => (
              <option
                key={org.id}
                value={String(org.id)}
                className="bg-[var(--bg-card)] text-[var(--text-primary)]"
              >
                🏢 {org.name} ({org.slug})
              </option>
            ))}
          </select>
          <p className="text-[11px] text-[var(--text-secondary)]">
            {targetScope === 'owner'
              ? t(
                  'settings.email.ownerIsolationHint',
                  'Tenants can NEVER view or send through Platform Owner SMTP. Only Superadmin can dispatch emails from this server.'
                )
              : t('settings.email.tenantScopeHint', {
                  defaultValue: 'Dedicated SMTP settings strictly isolated to tenant "{{org}}".',
                  org: activeScopeOrg?.name || '',
                })}
          </p>
        </div>
      ) : (
        <div className="p-3.5 rounded-2xl bg-brand-lime/10 border border-brand-lime/25 text-xs text-[var(--text-primary)] flex items-start gap-2.5">
          <span className="text-sm shrink-0">🔒</span>
          <div>
            <div className="font-bold">
              {t('settings.email.tenantIsolatedTitle', 'Tenant-Isolated SMTP Server')}
            </div>
            <div className="text-[11px] text-[var(--text-secondary)] mt-0.5">
              {t(
                'settings.email.tenantIsolatedDesc',
                'This SMTP configuration applies exclusively to your organization. If disabled, user email notifications remain inactive for your tenant.'
              )}
            </div>
          </div>
        </div>
      )}

      {isLoading ? (
        <div className="py-12 text-center text-xs font-mono text-[var(--text-secondary)]">
          {t('common.loading', 'Loading...')}
        </div>
      ) : (
        <form
          onSubmit={handleSave}
          autoComplete="off"
          className="p-6 rounded-2xl bg-[var(--bg-card)] border border-[var(--glass-border)] space-y-5 shadow-sm"
        >
          {/* Master Enable Toggle */}
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pb-4 border-b border-[var(--glass-border)]">
            <div>
              <h4 className="text-xs font-bold uppercase tracking-wider text-[var(--text-primary)]">
                {t('settings.email.masterSectionTitle', 'SMTP Transport Configuration')}
              </h4>
              <p className="text-[11px] text-[var(--text-secondary)] mt-0.5">
                {t(
                  'settings.email.masterSectionDesc',
                  'Enable email dispatch for user onboarding, credential updates, and access reminders.'
                )}
              </p>
            </div>

            <div className="flex items-center gap-2.5 shrink-0">
              <span className="text-xs font-bold text-[var(--text-primary)]">
                {t('settings.email.enableMaster', 'Enable Email Dispatch')}
              </span>
              <button
                type="button"
                role="switch"
                aria-checked={enabled}
                onClick={() => setEnabled((v) => !v)}
                className={`relative inline-flex h-5 w-9 items-center rounded-full transition-colors cursor-pointer ${
                  enabled ? 'bg-brand-lime' : 'bg-white/15 border border-[var(--glass-border)]'
                }`}
              >
                <span
                  className={`inline-block h-3.5 w-3.5 transform rounded-full bg-black transition-transform ${
                    enabled ? 'translate-x-4' : 'translate-x-1'
                  }`}
                />
              </button>
            </div>
          </div>

          {/* Host & Port + Encryption + Auth + Sender */}
          <div className={`space-y-5 transition-opacity ${!enabled ? 'opacity-60' : ''}`}>
            <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
              <div className="space-y-1 md:col-span-2">
                <label className="text-[10px] uppercase font-bold text-[var(--text-secondary)] tracking-wider block">
                  {t('settings.email.smtpHost', 'SMTP Server Host / Address')}
                </label>
                <input
                  type="text"
                  name="smtp_host"
                  autoComplete="off"
                  placeholder="smtp.example.com"
                  value={smtpHost}
                  onChange={(e) => setSmtpHost(e.target.value)}
                  className="w-full bg-[var(--input-bg)] border border-[var(--glass-border)] rounded-xl p-2.5 text-xs outline-none focus:border-brand-lime text-[var(--text-primary)] font-mono"
                />
              </div>

              <div className="space-y-1">
                <label className="text-[10px] uppercase font-bold text-[var(--text-secondary)] tracking-wider block">
                  {t('settings.email.smtpPort', 'SMTP Port')}
                </label>
                <input
                  type="number"
                  min={1}
                  max={65535}
                  name="smtp_port"
                  value={smtpPort}
                  onChange={(e) => setSmtpPort(parseInt(e.target.value, 10) || 587)}
                  className="w-full bg-[var(--input-bg)] border border-[var(--glass-border)] rounded-xl p-2.5 text-xs outline-none focus:border-brand-lime text-[var(--text-primary)] font-mono"
                />
              </div>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
              <div className="space-y-1">
                <label className="text-[10px] uppercase font-bold text-[var(--text-secondary)] tracking-wider block">
                  {t('settings.email.smtpEncryption', 'Encryption Protocol')}
                </label>
                <select
                  value={smtpEncryption}
                  onChange={(e) => handleEncryptionChange(e.target.value as 'tls' | 'ssl' | 'none')}
                  className="w-full bg-[var(--input-bg)] border border-[var(--glass-border)] rounded-xl p-2.5 text-xs outline-none focus:border-brand-lime text-[var(--text-primary)] font-mono cursor-pointer"
                >
                  <option value="tls" className="bg-[var(--bg-card)] text-[var(--text-primary)]">
                    STARTTLS (Port 587 / 25)
                  </option>
                  <option value="ssl" className="bg-[var(--bg-card)] text-[var(--text-primary)]">
                    SSL / TLS (Port 465)
                  </option>
                  <option value="none" className="bg-[var(--bg-card)] text-[var(--text-primary)]">
                    {t('settings.email.encNone', 'None / Plain Text (Port 25)')}
                  </option>
                </select>
              </div>

              <div className="space-y-1">
                <label className="text-[10px] uppercase font-bold text-[var(--text-secondary)] tracking-wider block">
                  {t('settings.email.smtpUser', 'SMTP Username / Auth Account')}
                </label>
                <input
                  type="text"
                  name="smtp_auth_user"
                  autoComplete="off"
                  placeholder="notifications@example.com"
                  value={smtpUser}
                  onChange={(e) => setSmtpUser(e.target.value)}
                  className="w-full bg-[var(--input-bg)] border border-[var(--glass-border)] rounded-xl p-2.5 text-xs outline-none focus:border-brand-lime text-[var(--text-primary)] font-mono"
                />
              </div>

              <div className="space-y-1">
                <label className="text-[10px] uppercase font-bold text-[var(--text-secondary)] tracking-wider block">
                  {t('settings.email.smtpPassword', 'SMTP Password / App Secret')}
                </label>
                <div className="relative">
                  <input
                    type={showPassword ? 'text' : 'password'}
                    name="smtp_auth_secret"
                    autoComplete="new-password"
                    placeholder={
                      isPasswordStored && !smtpPassword
                        ? t('settings.email.passwordSavedPlaceholder', '•••••• (Stored encrypted)')
                        : '••••••••••••'
                    }
                    value={smtpPassword}
                    onChange={(e) => {
                      setSmtpPassword(e.target.value);
                      setShowStoredHint(false);
                    }}
                    className="w-full bg-[var(--input-bg)] border border-[var(--glass-border)] rounded-xl p-2.5 pr-9 text-xs outline-none focus:border-brand-lime text-[var(--text-primary)] font-mono"
                  />
                  <button
                    type="button"
                    onClick={() => {
                      if (isPasswordStored && !smtpPassword) {
                        setShowStoredHint((prev) => !prev);
                      } else {
                        setShowPassword((prev) => !prev);
                      }
                    }}
                    className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[var(--text-secondary)] hover:text-[var(--text-primary)] text-xs cursor-pointer select-none"
                    title={showPassword ? t('common.hide', 'Hide') : t('common.show', 'Show')}
                  >
                    {showPassword ? '🙈' : '👁️'}
                  </button>
                </div>
                {showStoredHint && isPasswordStored && !smtpPassword && (
                  <span className="text-[10px] text-brand-lime block mt-1">
                    ℹ️{' '}
                    {t(
                      'settings.email.passwordStoredNote',
                      'Password is encrypted on the server and cannot be viewed in plaintext. Type a new password to overwrite.'
                    )}
                  </span>
                )}
              </div>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
              <div className="space-y-1">
                <label className="text-[10px] uppercase font-bold text-[var(--text-secondary)] tracking-wider block">
                  {t('settings.email.senderName', 'Sender Display Name')}
                </label>
                <input
                  type="text"
                  name="smtp_sender_name"
                  placeholder="CloudHub NOC"
                  value={senderName}
                  onChange={(e) => setSenderName(e.target.value)}
                  className="w-full bg-[var(--input-bg)] border border-[var(--glass-border)] rounded-xl p-2.5 text-xs outline-none focus:border-brand-lime text-[var(--text-primary)]"
                />
              </div>

              <div className="space-y-1">
                <label className="text-[10px] uppercase font-bold text-[var(--text-secondary)] tracking-wider block">
                  {t('settings.email.senderEmail', 'Sender Address (FROM Email)')}
                </label>
                <input
                  type="email"
                  name="smtp_sender_email"
                  placeholder="cloudhub-noreply@example.com"
                  value={senderEmail}
                  onChange={(e) => setSenderEmail(e.target.value)}
                  className="w-full bg-[var(--input-bg)] border border-[var(--glass-border)] rounded-xl p-2.5 text-xs outline-none focus:border-brand-lime text-[var(--text-primary)] font-mono"
                />
              </div>

              <div className="space-y-1">
                <label className="text-[10px] uppercase font-bold text-[var(--text-secondary)] tracking-wider block">
                  {t('settings.email.testRecipient', 'Test Recipient Address (TO Email)')}
                </label>
                <input
                  type="email"
                  name="smtp_test_recipient"
                  placeholder="admin-test@example.com"
                  value={testRecipientEmail}
                  onChange={(e) => setTestRecipientEmail(e.target.value)}
                  className="w-full bg-[var(--input-bg)] border border-[var(--glass-border)] rounded-xl p-2.5 text-xs outline-none focus:border-brand-lime text-[var(--text-primary)] font-mono"
                />
              </div>
            </div>
          </div>

          {/* Feedback Banners */}
          {saveFeedback && (
            <div
              className={`p-3 rounded-xl border text-xs font-mono ${
                saveFeedback.type === 'success'
                  ? 'bg-brand-lime/10 border-brand-lime/30 text-brand-lime'
                  : 'bg-red-500/10 border-red-500/30 text-red-400'
              }`}
            >
              {saveFeedback.type === 'success' ? '✓ ' : '⚠️ '}
              {saveFeedback.text}
            </div>
          )}

          {testFeedback && (
            <div
              className={`p-3 rounded-xl border text-xs font-mono break-words ${
                testFeedback.type === 'success'
                  ? 'bg-brand-lime/10 border-brand-lime/30 text-brand-lime'
                  : 'bg-red-500/10 border-red-500/30 text-red-400'
              }`}
            >
              {testFeedback.type === 'success' ? '✓ ' : '⚠️ '}
              {testFeedback.text}
            </div>
          )}

          {/* Action Buttons */}
          <div className="flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-3 pt-2 border-t border-[var(--glass-border)]">
            <button
              type="button"
              onClick={handleTest}
              disabled={isTesting || !smtpHost.trim() || !testRecipientEmail.trim()}
              className="px-4 py-2 bg-brand-lime/15 hover:bg-brand-lime/25 text-brand-lime border border-brand-lime/30 rounded-xl text-xs font-bold uppercase tracking-wider transition-all cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed flex items-center justify-center gap-2"
            >
              {isTesting ? (
                <>
                  <span className="w-3.5 h-3.5 border-2 border-brand-lime border-t-transparent rounded-full animate-spin" />
                  <span>{t('settings.email.testing', 'Testing Connection...')}</span>
                </>
              ) : (
                <>
                  <span>📨</span>
                  <span>{t('settings.email.testButton', 'TEST SMTP CONNECTION')}</span>
                </>
              )}
            </button>

            <button
              type="submit"
              disabled={isSaving}
              className="px-5 py-2.5 rounded-xl bg-brand-lime text-black font-bold text-xs tracking-wide hover:bg-brand-lime/90 transition-all shadow-sm cursor-pointer disabled:opacity-50"
            >
              {isSaving
                ? t('common.saving', 'Saving...')
                : t('settings.email.saveButton', 'Save SMTP Settings')}
            </button>
          </div>
        </form>
      )}
    </div>
  );
};
