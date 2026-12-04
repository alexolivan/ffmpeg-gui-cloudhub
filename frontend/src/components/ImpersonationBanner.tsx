import React, { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import type { ImpersonationCandidate, User } from '../types/hub';
import { AlertTriangleIcon, ChevronDownIcon, LogoutIcon } from './Icons';

interface ImpersonationBannerProps {
  currentUser: User;
  candidates: ImpersonationCandidate[];
  isSwitching?: boolean;
  onSelectUser: (userId: number) => void;
  onStopImpersonation: () => void;
}

/**
 * Distinct top meta-UI bar rendered exclusively during active impersonation so admins
 * always see who they are emulating and can switch or return to their real identity in one click.
 */
export const ImpersonationBanner: React.FC<ImpersonationBannerProps> = ({
  currentUser,
  candidates,
  isSwitching = false,
  onSelectUser,
  onStopImpersonation,
}) => {
  const { t } = useTranslation();
  const imp = currentUser.impersonation;

  const quickSwitchGroups = useMemo(() => {
    const groups = new Map<string, ImpersonationCandidate[]>();
    candidates.forEach((c) => {
      const label = c.org_name || 'Tenant';
      if (!groups.has(label)) groups.set(label, []);
      groups.get(label)!.push(c);
    });
    return Array.from(groups.entries());
  }, [candidates]);

  if (!imp?.active || !imp.actor) {
    return null;
  }

  const actor = imp.actor;
  const targetRoleLabel =
    currentUser.role === 'org_admin' || currentUser.role === 'tenant_admin'
      ? t('auth.roleAdmin', 'Tenant Admin')
      : t('auth.roleOperator', 'Operator');

  return (
    <div
      role="region"
      aria-label="Impersonation Meta Bar"
      className="w-full shrink-0 bg-amber-500/15 border-b-2 border-dashed border-amber-500/60 px-4 py-2 backdrop-blur-md z-40"
    >
      <div className="flex flex-wrap items-center justify-between gap-2.5 max-w-full">
        {/* Left: Hidden Meta-UI badge + Target & Audited Real Actor summary */}
        <div className="flex flex-wrap items-center gap-2.5 min-w-0">
          <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md bg-amber-500/20 border border-dashed border-amber-500/50 text-[10px] font-mono font-bold uppercase tracking-wider text-amber-500 shrink-0">
            <AlertTriangleIcon size={12} />
            {t('impersonation.hiddenBadge', 'ADMIN META-UI · HIDDEN FROM USER')}
          </span>

          <span className="text-xs font-medium text-[var(--text-primary)] truncate">
            {t('impersonation.bannerSummary', {
              target: currentUser.username,
              role: targetRoleLabel,
              actor: actor.username,
              defaultValue: 'Viewing as @{{target}} ({{role}}) · Audited actor: @{{actor}}',
            })}
          </span>
        </div>

        {/* Right: Quick user switcher + Exit back to admin button */}
        <div className="flex items-center gap-2 shrink-0">
          {candidates.length > 0 && (
            <div className="relative">
              <select
                value={currentUser.id}
                disabled={isSwitching}
                onChange={(e) => {
                  const nextId = Number(e.target.value);
                  if (nextId && nextId !== currentUser.id) {
                    onSelectUser(nextId);
                  }
                }}
                aria-label={t('impersonation.switchQuickLabel', 'Quick switch')}
                className="appearance-none bg-[var(--bg-card)] border border-dashed border-amber-500/50 text-[var(--text-primary)] text-xs rounded-lg pl-2.5 pr-7 py-1.5 font-mono cursor-pointer focus:outline-none focus:ring-1 focus:ring-amber-500 disabled:opacity-50 max-w-[220px] truncate"
              >
                {quickSwitchGroups.map(([orgName, list]) => (
                  <optgroup key={orgName} label={`🏢 ${orgName}`} className="bg-[var(--bg-card)] text-[var(--text-primary)]">
                    {list.map((cand) => (
                      <option key={cand.id} value={cand.id} className="bg-[var(--bg-card)] text-[var(--text-primary)]">
                        @{cand.username} ({cand.role === 'org_admin' ? 'Admin' : 'Op'})
                      </option>
                    ))}
                  </optgroup>
                ))}
              </select>
              <div className="pointer-events-none absolute inset-y-0 right-0 flex items-center px-2 text-amber-500">
                <ChevronDownIcon size={12} />
              </div>
            </div>
          )}

          <button
            type="button"
            disabled={isSwitching}
            onClick={onStopImpersonation}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-amber-500 hover:bg-amber-400 text-black font-bold text-xs shadow-sm transition-all cursor-pointer disabled:opacity-50"
          >
            <LogoutIcon size={13} />
            <span>
              {t('impersonation.exitButton', {
                actor: actor.username,
                defaultValue: 'Exit · Back to @{{actor}}',
              })}
            </span>
          </button>
        </div>
      </div>
    </div>
  );
};

export default ImpersonationBanner;
