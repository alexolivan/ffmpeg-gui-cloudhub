import React, { useState, useEffect, useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import type {
  User,
  Organization,
  NodeGroup,
  UserRole,
  EmailAvailability,
  EmailNotificationResult,
} from '../../../types/hub';
import { PlusIcon, TrashIcon, UsersIcon, EditIcon, MailIcon } from '../../Icons';

interface UsersTabProps {
  currentUser: User;
  selectedOrgId: number | null;
}

export const UsersTab: React.FC<UsersTabProps> = ({ currentUser, selectedOrgId }) => {
  const { t, i18n } = useTranslation();
  const [users, setUsers] = useState<User[]>([]);
  const [orgs, setOrgs] = useState<Organization[]>([]);
  const [allGroups, setAllGroups] = useState<NodeGroup[]>([]);
  const [modalGroups, setModalGroups] = useState<NodeGroup[]>([]);
  const [isLoading, setIsLoading] = useState(true);

  // Filter out the virtual 'default' tenant (identified strictly by slug)
  const defaultOrgId = useMemo(
    () => orgs.find((o) => o.slug === 'default')?.id ?? null,
    [orgs]
  );

  const realOrgs = useMemo(() => {
    return orgs.filter((o) => o.slug !== 'default');
  }, [orgs]);

  // Search & Role Filter State
  const [searchQuery, setSearchQuery] = useState('');
  const [roleFilter, setRoleFilter] = useState<'all' | 'admins' | 'operators'>('all');

  // Modal State
  const [showCreateModal, setShowCreateModal] = useState(false);
  const [modalOrgId, setModalOrgId] = useState<number>(0);
  const [newUsername, setNewUsername] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [newEmail, setNewEmail] = useState('');
  const [sendWelcomeEmail, setSendWelcomeEmail] = useState(false);
  const [createMailSource, setCreateMailSource] = useState<'owner' | 'tenant'>('tenant');
  const [createMailAvail, setCreateMailAvail] = useState<EmailAvailability | null>(null);
  const [newRole, setNewRole] = useState<UserRole>('group_operator');
  const [selectedGroupIds, setSelectedGroupIds] = useState<number[]>([]);
  const [newAllGroupsAccess, setNewAllGroupsAccess] = useState(false);
  const [newIncludeUngrouped, setNewIncludeUngrouped] = useState(false);
  const [isCreating, setIsCreating] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Edit User State
  const [editingUser, setEditingUser] = useState<User | null>(null);
  const [editRawUsername, setEditRawUsername] = useState('');
  const [editUsePrefix, setEditUsePrefix] = useState(true);
  const [editRole, setEditRole] = useState<UserRole>('group_operator');
  const [editPassword, setEditPassword] = useState('');
  const [showEditPassword, setShowEditPassword] = useState(false);
  const [editEmail, setEditEmail] = useState('');
  const [sendUpdateEmail, setSendUpdateEmail] = useState(false);
  const [editMailSource, setEditMailSource] = useState<'owner' | 'tenant'>('tenant');
  const [editMailAvail, setEditMailAvail] = useState<EmailAvailability | null>(null);
  const [editOrgId, setEditOrgId] = useState<number>(0);
  const [editSelectedGroupIds, setEditSelectedGroupIds] = useState<number[]>([]);
  const [editAllGroupsAccess, setEditAllGroupsAccess] = useState(false);
  const [editIncludeUngrouped, setEditIncludeUngrouped] = useState(false);
  const [editGroupsList, setEditGroupsList] = useState<NodeGroup[]>([]);
  const [isUpdatingUser, setIsUpdatingUser] = useState(false);
  const [editErrorMsg, setEditErrorMsg] = useState<string | null>(null);

  // Access info resend modal & feedback banner
  const [resendUser, setResendUser] = useState<User | null>(null);
  const [resendMailSource, setResendMailSource] = useState<'owner' | 'tenant'>('tenant');
  const [resendMailAvail, setResendMailAvail] = useState<EmailAvailability | null>(null);
  const [isSendingAccessEmail, setIsSendingAccessEmail] = useState(false);
  const [resendErrorMsg, setResendErrorMsg] = useState<string | null>(null);
  const [mailBanner, setMailBanner] = useState<{ type: 'success' | 'warning'; text: string } | null>(null);

  const isSuperadmin = currentUser.role === 'superadmin';

  const targetOrgSlug = useMemo(() => {
    const targetOrgId = isSuperadmin ? modalOrgId : currentUser.org_id;
    const found = orgs.find((o) => o.id === targetOrgId);
    return found?.slug || '';
  }, [isSuperadmin, modalOrgId, currentUser.org_id, orgs]);

  const editOrgSlug = useMemo(() => {
    const targetOrgId = isSuperadmin ? editOrgId : currentUser.org_id;
    const found = orgs.find((o) => o.id === targetOrgId);
    return found?.slug || '';
  }, [isSuperadmin, editOrgId, currentUser.org_id, orgs]);

  const fetchUsers = async () => {
    setIsLoading(true);
    try {
      const res = await fetch('/api/hub/users', { credentials: 'include' });
      if (res.ok) {
        setUsers(await res.json());
      }
    } catch (err) {
      console.error('Failed to load users:', err);
    } finally {
      setIsLoading(false);
    }
  };

  const fetchOrgs = async () => {
    try {
      const res = await fetch('/api/hub/orgs', { credentials: 'include' });
      if (res.ok) {
        const orgsData: Organization[] = await res.json();
        setOrgs(orgsData);
      }
    } catch (err) {
      console.error('Failed to load orgs for users:', err);
    }
  };

  const fetchAllGroups = async () => {
    try {
      const res = await fetch('/api/hub/groups', { credentials: 'include' });
      if (res.ok) {
        setAllGroups(await res.json());
      }
    } catch (err) {
      console.error('Failed to load groups dictionary:', err);
    }
  };

  useEffect(() => {
    fetchUsers();
    fetchOrgs();
    fetchAllGroups();
  }, []);

  // Map of group_id -> group_name for fast lookup
  const groupMap = useMemo(() => {
    const map: Record<number, string> = {};
    allGroups.forEach((g) => {
      map[g.id] = g.name;
    });
    return map;
  }, [allGroups]);

  // Sync modalOrgId when selectedOrgId or realOrgs change
  useEffect(() => {
    if (selectedOrgId && selectedOrgId !== defaultOrgId) {
      setModalOrgId(selectedOrgId);
    } else if (realOrgs.length > 0) {
      setModalOrgId(realOrgs[0].id);
    }
  }, [selectedOrgId, realOrgs, defaultOrgId]);

  // Load groups & email availability for the target tenant inside the create modal
  useEffect(() => {
    const targetOrg = isSuperadmin ? modalOrgId : currentUser.org_id;
    if (targetOrg && targetOrg !== defaultOrgId) {
      fetch(`/api/hub/orgs/${targetOrg}/groups`, { credentials: 'include' })
        .then((r) => (r.ok ? r.json() : []))
        .then((loadedGroups: NodeGroup[]) => {
          setModalGroups(loadedGroups);
          // Default to All Tenant Appliances when the tenant has no groups yet
          setNewAllGroupsAccess(loadedGroups.length === 0);
          setNewIncludeUngrouped(false);
        })
        .catch(() => {
          setModalGroups([]);
          setNewAllGroupsAccess(true);
          setNewIncludeUngrouped(false);
        });

      fetch(`/api/hub/email/availability?org_id=${targetOrg}`, { credentials: 'include' })
        .then((r) => (r.ok ? r.json() : null))
        .then((avail: EmailAvailability | null) => {
          setCreateMailAvail(avail);
          if (avail?.allowed_sources?.length) {
            setCreateMailSource(avail.allowed_sources[0]);
          } else {
            setSendWelcomeEmail(false);
          }
        })
        .catch(() => {
          setCreateMailAvail(null);
          setSendWelcomeEmail(false);
        });
    } else {
      setModalGroups([]);
      setCreateMailAvail(null);
    }
  }, [modalOrgId, currentUser.org_id, isSuperadmin, defaultOrgId, showCreateModal]);

  // Load groups & email availability for the target tenant inside the edit modal
  useEffect(() => {
    if (editingUser) {
      const targetOrg = isSuperadmin ? editOrgId : currentUser.org_id;
      if (targetOrg && targetOrg !== defaultOrgId) {
        fetch(`/api/hub/orgs/${targetOrg}/groups`, { credentials: 'include' })
          .then((r) => (r.ok ? r.json() : []))
          .then(setEditGroupsList)
          .catch(() => setEditGroupsList([]));

        fetch(`/api/hub/email/availability?org_id=${targetOrg}`, { credentials: 'include' })
          .then((r) => (r.ok ? r.json() : null))
          .then((avail: EmailAvailability | null) => {
            setEditMailAvail(avail);
            if (avail?.allowed_sources?.length) {
              setEditMailSource(avail.allowed_sources[0]);
            } else {
              setSendUpdateEmail(false);
            }
          })
          .catch(() => {
            setEditMailAvail(null);
            setSendUpdateEmail(false);
          });
      } else {
        setEditGroupsList([]);
        setEditMailAvail(null);
      }
    }
  }, [editingUser, editOrgId, currentUser.org_id, isSuperadmin, defaultOrgId]);

  const applyEmailNotificationBanner = (notif?: EmailNotificationResult | null) => {
    if (!notif || !notif.requested) return;
    if (notif.sent) {
      setMailBanner({
        type: 'success',
        text: t('settings.email.deliverySent', {
          defaultValue: 'Email sent to {{recipient}} (via {{source}}).',
          recipient: notif.recipient || '',
          source: notif.source === 'owner' ? 'Owner SMTP' : 'Tenant SMTP',
        }),
      });
    } else {
      setMailBanner({
        type: 'warning',
        text: t('settings.email.deliveryFailed', {
          defaultValue: 'Account saved, but email delivery failed: {{error}}',
          error: notif.error || 'Unknown SMTP error',
        }),
      });
    }
  };

  const openResendAccessModal = (user: User) => {
    setResendUser(user);
    setResendErrorMsg(null);
    const targetOrg = user.org_id || currentUser.org_id;
    const url = targetOrg
      ? `/api/hub/email/availability?org_id=${targetOrg}`
      : '/api/hub/email/availability';
    fetch(url, { credentials: 'include' })
      .then((r) => (r.ok ? r.json() : null))
      .then((avail: EmailAvailability | null) => {
        setResendMailAvail(avail);
        if (avail?.allowed_sources?.length) {
          setResendMailSource(avail.allowed_sources[0]);
        }
      })
      .catch(() => setResendMailAvail(null));
  };

  const handleConfirmResendAccess = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!resendUser) return;
    setIsSendingAccessEmail(true);
    setResendErrorMsg(null);

    try {
      const payload: Record<string, any> = {
        lang: i18n.language || 'en',
      };
      if (isSuperadmin) {
        payload.mail_source = resendMailSource;
      }
      const res = await fetch(`/api/hub/users/${resendUser.id}/send-access-email`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify(payload),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        applyEmailNotificationBanner(data.email_notification);
        setResendUser(null);
      } else {
        setResendErrorMsg(data.detail || t('settings.email.testError', 'Failed to send email.'));
      }
    } catch (err: any) {
      setResendErrorMsg(err.message || 'Error sending email.');
    } finally {
      setIsSendingAccessEmail(false);
    }
  };

  const openEditUserModal = (user: User) => {
    setEditingUser(user);
    setEditRole(user.role);
    setEditPassword('');
    setShowEditPassword(false);
    setEditEmail(user.email || '');
    setSendUpdateEmail(false);
    const targetOrgId = user.org_id && user.org_id !== defaultOrgId ? user.org_id : (realOrgs[0]?.id ?? 0);
    setEditOrgId(targetOrgId);
    setEditSelectedGroupIds(user.group_ids || []);
    setEditAllGroupsAccess(Boolean(user.all_groups_access));
    setEditIncludeUngrouped(Boolean(user.include_ungrouped));
    setEditErrorMsg(null);

    const targetOrg = orgs.find((o) => o.id === targetOrgId);
    const slug = targetOrg?.slug || '';
    if (slug && user.username.startsWith(`${slug}_`)) {
      setEditRawUsername(user.username.slice(slug.length + 1));
      setEditUsePrefix(true);
    } else {
      setEditRawUsername(user.username);
      setEditUsePrefix(false);
    }
  };

  const handleUpdateUser = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editingUser) return;

    const targetOrg = orgs.find((o) => o.id === (isSuperadmin ? editOrgId : currentUser.org_id));
    const slug = targetOrg?.slug || '';
    const finalUsername = editUsePrefix && slug ? `${slug}_${editRawUsername.trim()}` : editRawUsername.trim();

    if (!finalUsername) {
      setEditErrorMsg('Username is required.');
      return;
    }

    setIsUpdatingUser(true);
    setEditErrorMsg(null);

    const payload: Record<string, any> = {
      username: finalUsername,
      email: editEmail.trim(),
      role: editRole,
      group_ids: editRole === 'group_operator' && !editAllGroupsAccess ? editSelectedGroupIds : [],
      all_groups_access: editRole === 'group_operator' ? editAllGroupsAccess : false,
      include_ungrouped: editRole === 'group_operator' && !editAllGroupsAccess ? editIncludeUngrouped : false,
      send_notification_email: Boolean(sendUpdateEmail && editEmail.trim() && editMailAvail?.can_send),
      lang: i18n.language || 'en',
    };
    if (payload.send_notification_email && isSuperadmin) {
      payload.mail_source = editMailSource;
    }
    if (isSuperadmin && editOrgId && editOrgId !== defaultOrgId) {
      payload.org_id = editOrgId;
    }
    if (editPassword && editPassword.trim()) {
      payload.password = editPassword;
    }

    try {
      const res = await fetch(`/api/hub/users/${editingUser.id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify(payload),
      });

      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        applyEmailNotificationBanner(data.email_notification);
        setEditingUser(null);
        fetchUsers();
      } else {
        setEditErrorMsg(data.detail || 'Failed to update user.');
      }
    } catch (err: any) {
      setEditErrorMsg(err.message || 'Error updating user.');
    } finally {
      setIsUpdatingUser(false);
    }
  };

  const handleCreateUser = async (e: React.FormEvent) => {
    e.preventDefault();
    const targetOrgId = isSuperadmin ? modalOrgId : currentUser.org_id;
    if (!targetOrgId || targetOrgId === defaultOrgId) {
      setErrorMsg('Please select a valid tenant organization.');
      return;
    }

    const targetOrg = orgs.find((o) => o.id === targetOrgId);
    const slug = targetOrg?.slug || '';
    const finalUsername = slug ? `${slug}_${newUsername.trim()}` : newUsername.trim();

    if (!newUsername.trim() || !newPassword.trim()) {
      setErrorMsg('Username and password are required.');
      return;
    }

    setIsCreating(true);
    setErrorMsg(null);

    try {
      const shouldSendWelcome = Boolean(
        sendWelcomeEmail && newEmail.trim() && createMailAvail?.can_send
      );
      const createPayload: Record<string, any> = {
        username: finalUsername,
        password: newPassword,
        email: newEmail.trim(),
        role: newRole,
        org_id: targetOrgId,
        group_ids: newRole === 'group_operator' && !newAllGroupsAccess ? selectedGroupIds : [],
        all_groups_access: newRole === 'group_operator' ? newAllGroupsAccess : false,
        include_ungrouped: newRole === 'group_operator' && !newAllGroupsAccess ? newIncludeUngrouped : false,
        send_welcome_email: shouldSendWelcome,
        lang: i18n.language || 'en',
      };
      if (shouldSendWelcome && isSuperadmin) {
        createPayload.mail_source = createMailSource;
      }

      const res = await fetch('/api/hub/users', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify(createPayload),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        applyEmailNotificationBanner(data.email_notification);
        setShowCreateModal(false);
        setNewUsername('');
        setNewPassword('');
        setNewEmail('');
        setSendWelcomeEmail(false);
        setSelectedGroupIds([]);
        setNewAllGroupsAccess(false);
        setNewIncludeUngrouped(false);
        fetchUsers();
      } else {
        setErrorMsg(data.detail || 'Failed to create user.');
      }
    } catch (err: any) {
      setErrorMsg(err.message || 'Error creating user.');
    } finally {
      setIsCreating(false);
    }
  };

  const handleDeleteUser = async (user: User) => {
    if (user.id === currentUser.id) {
      alert(t('settings.cannotDeleteSelf', 'You cannot delete your own active user account.'));
      return;
    }

    if (
      !confirm(
        t('settings.confirmDeleteUser', {
          defaultValue: 'Are you sure you want to delete user "{{username}}"?',
          username: user.username,
        })
      )
    ) {
      return;
    }

    try {
      const res = await fetch(`/api/hub/users/${user.id}`, {
        method: 'DELETE',
        credentials: 'include',
      });
      if (res.ok) {
        fetchUsers();
      }
    } catch (err) {
      console.error('Failed to delete user:', err);
    }
  };

  // ── Scoping and Filters (Strictly Tenant Users - Root Superadmin is Excluded) ──
  const tenantScopedUsers = useMemo(() => {
    return users.filter((u) => {
      // Exclude root superadmin from tenant users management
      if (u.role === 'superadmin') return false;

      if (isSuperadmin) {
        if (selectedOrgId && selectedOrgId !== defaultOrgId) {
          return u.org_id === selectedOrgId;
        }
        return true; // Show all users belonging to real tenants
      }
      return u.org_id === currentUser.org_id;
    });
  }, [users, isSuperadmin, selectedOrgId, currentUser.org_id]);

  const filteredUsers = useMemo(() => {
    return tenantScopedUsers.filter((u) => {
      // Search query filter
      if (searchQuery.trim()) {
        const q = searchQuery.toLowerCase().trim();
        const matchesName = u.username.toLowerCase().includes(q);
        const matchesOrg = u.org_name?.toLowerCase().includes(q);
        const matchesEmail = u.email?.toLowerCase().includes(q);
        if (!matchesName && !matchesOrg && !matchesEmail) return false;
      }

      // Role filter
      if (roleFilter === 'admins') {
        if (u.role !== 'org_admin') return false;
      } else if (roleFilter === 'operators') {
        if (u.role !== 'group_operator') return false;
      }

      return true;
    });
  }, [tenantScopedUsers, searchQuery, roleFilter]);

  // ── Render Individual User Card ──
  const renderUserCard = (u: User) => {
    // Resolve group names
    const resolvedGroupNames: string[] = [];
    if (u.groups && u.groups.length > 0) {
      u.groups.forEach((g) => resolvedGroupNames.push(g.name));
    } else if (u.group_names && u.group_names.length > 0) {
      resolvedGroupNames.push(...u.group_names);
    } else if (u.group_ids && u.group_ids.length > 0) {
      u.group_ids.forEach((gid) => {
        resolvedGroupNames.push(groupMap[gid] || `Group #${gid}`);
      });
    }

    return (
      <div
        key={u.id}
        className="bg-[var(--bg-card)] border border-[var(--glass-border)] rounded-2xl p-5 shadow-sm space-y-3 relative group hover:border-brand-lime/30 transition-all"
      >
        <div className="flex items-start justify-between">
          <div className="flex items-center gap-3">
            <div
              className={`w-10 h-10 rounded-xl flex items-center justify-center ${
                u.role === 'org_admin'
                  ? 'bg-brand-lime/10 border border-brand-lime/30 text-brand-lime'
                  : 'bg-white/5 border border-[var(--glass-border)] text-[var(--text-secondary)]'
              }`}
            >
              <UsersIcon size={20} />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h4 className="text-sm font-bold text-[var(--text-primary)] font-mono">{u.username}</h4>
                <span
                  className={`px-2 py-0.5 rounded-md text-[10px] font-mono font-bold tracking-wider uppercase ${
                    u.role === 'org_admin'
                      ? 'bg-brand-lime/10 text-brand-lime border border-brand-lime/30'
                      : 'bg-white/10 text-[var(--text-secondary)] border border-[var(--glass-border)]'
                  }`}
                >
                  {u.role === 'org_admin' ? 'Tenant Admin' : 'Operator'}
                </span>
              </div>

              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 mt-1">
                <span className="text-[11px] text-[var(--text-secondary)] font-mono flex items-center gap-1">
                  🏢 {u.org_name || 'Tenant Organization'}
                </span>
                {u.email && (
                  <span className="text-[11px] text-[var(--text-secondary)] font-mono flex items-center gap-1 truncate max-w-[200px]">
                    <MailIcon size={12} className="shrink-0 text-brand-lime" />
                    <span className="truncate">{u.email}</span>
                  </span>
                )}
              </div>
            </div>
          </div>

          {u.id !== currentUser.id && (isSuperadmin || u.role === 'group_operator') && (
            <div className="flex items-center gap-1 opacity-0 group-hover:opacity-100 transition-opacity">
              {u.email && (
                <button
                  type="button"
                  onClick={() => openResendAccessModal(u)}
                  className="p-1.5 rounded-lg text-[var(--text-secondary)] hover:text-brand-lime hover:bg-white/5 transition-all cursor-pointer"
                  title={t('settings.email.sendAccessTitle', 'Send Access Info Email')}
                >
                  <MailIcon size={15} />
                </button>
              )}
              <button
                onClick={() => openEditUserModal(u)}
                className="p-1.5 rounded-lg text-[var(--text-secondary)] hover:text-brand-lime hover:bg-white/5 transition-all cursor-pointer"
                title={t('common.edit', 'Edit User')}
              >
                <EditIcon size={15} />
              </button>
              <button
                onClick={() => handleDeleteUser(u)}
                className="p-1.5 rounded-lg text-red-400 hover:bg-red-500/10 transition-all cursor-pointer"
                title={t('common.delete', 'Delete User')}
              >
                <TrashIcon size={15} />
              </button>
            </div>
          )}
        </div>

        {u.role === 'org_admin' && (
          <div className="pt-2 border-t border-[var(--glass-border)] text-xs">
            <span className="text-[10px] text-[var(--text-secondary)] block uppercase font-mono mb-1 font-bold tracking-wider">
              {t('settings.permissionScope', 'Permission Scope')}:
            </span>
            <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-[11px] font-mono text-brand-lime bg-brand-lime/10 border border-brand-lime/20">
              🛡️ {t('settings.fullTenantGovernance', 'Full Tenant Scope')}
            </span>
          </div>
        )}

        {u.role === 'group_operator' && (
          <div className="pt-2 border-t border-[var(--glass-border)] text-xs">
            <span className="text-[10px] text-[var(--text-secondary)] block uppercase font-mono mb-1.5 font-bold tracking-wider">
              {t('settings.clusterScope', 'Cluster & Group Scope')}:
            </span>
            <div className="flex flex-wrap gap-1.5">
              {u.all_groups_access ? (
                <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-[11px] font-mono font-medium bg-brand-lime/10 border border-brand-lime/30 text-brand-lime">
                  ✓ {t('settings.scopeAllAppliances', 'All Tenant Appliances')}
                </span>
              ) : resolvedGroupNames.length > 0 || u.include_ungrouped ? (
                <>
                  {resolvedGroupNames.map((name, idx) => (
                    <span
                      key={idx}
                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-[11px] font-mono font-medium bg-brand-lime/10 border border-brand-lime/25 text-brand-lime"
                    >
                      🏷️ {name}
                    </span>
                  ))}
                  {u.include_ungrouped && (
                    <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-[11px] font-mono font-medium bg-cyan-500/10 border border-cyan-500/30 text-cyan-400">
                      📦 {t('settings.ungroupedBadge', 'Ungrouped Appliances')}
                    </span>
                  )}
                </>
              ) : (
                <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-[11px] font-mono italic text-[var(--text-secondary)] bg-white/5 border border-[var(--glass-border)]">
                  {t('settings.noAppliancesAssigned', 'No appliances assigned')}
                </span>
              )}
            </div>
          </div>
        )}
      </div>
    );
  };

  const renderOperatorScopeSelector = (
    groupsList: NodeGroup[],
    selectedIds: number[],
    onChangeIds: (ids: number[]) => void,
    allGroupsAccess: boolean,
    onChangeAllGroups: (val: boolean) => void,
    includeUngrouped: boolean,
    onChangeIncludeUngrouped: (val: boolean) => void
  ) => (
    <div className="space-y-2.5">
      <label className="block text-xs font-medium text-[var(--text-secondary)]">
        {t('settings.applianceScope', 'Appliance Access Scope')}
      </label>

      {/* Mutually exclusive 2-mode toggle */}
      <div className="grid grid-cols-2 gap-1.5 p-1 rounded-xl bg-[var(--input-bg)] border border-[var(--glass-border)]">
        <button
          type="button"
          onClick={() => onChangeAllGroups(true)}
          className={`px-2.5 py-1.5 rounded-lg text-[11px] font-semibold transition-all cursor-pointer ${
            allGroupsAccess
              ? 'bg-brand-lime text-black shadow-xs'
              : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
          }`}
        >
          {t('settings.scopeAllAppliances', 'All Tenant Appliances')}
        </button>
        <button
          type="button"
          onClick={() => onChangeAllGroups(false)}
          className={`px-2.5 py-1.5 rounded-lg text-[11px] font-semibold transition-all cursor-pointer ${
            !allGroupsAccess
              ? 'bg-brand-lime text-black shadow-xs'
              : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
          }`}
        >
          {t('settings.scopeSpecificGroups', 'Specific Groups')}
        </button>
      </div>

      {allGroupsAccess ? (
        <div className="p-2.5 rounded-xl bg-brand-lime/10 border border-brand-lime/25 text-[11px] text-[var(--text-primary)] leading-relaxed">
          {t(
            'settings.scopeAllAppliancesHint',
            'This operator can access all grouped, ungrouped, and future appliances in this tenant (subject to Team & Appliance permissions).'
          )}
        </div>
      ) : (
        <div className="max-h-36 overflow-y-auto space-y-1.5 p-2.5 bg-[var(--input-bg)] rounded-xl border border-[var(--glass-border)]">
          {groupsList.length > 0 ? (
            groupsList.map((grp) => (
              <label key={grp.id} className="flex items-center gap-2 text-xs text-[var(--text-primary)] cursor-pointer">
                <input
                  type="checkbox"
                  checked={selectedIds.includes(grp.id)}
                  onChange={(e) => {
                    if (e.target.checked) {
                      onChangeIds([...selectedIds, grp.id]);
                    } else {
                      onChangeIds(selectedIds.filter((id) => id !== grp.id));
                    }
                  }}
                  className="rounded accent-brand-lime"
                />
                <span>{grp.name}</span>
              </label>
            ))
          ) : (
            <p className="text-[11px] italic text-[var(--text-secondary)]">
              {t('settings.noGroupsInTenant', 'No appliance groups defined in this tenant yet.')}
            </p>
          )}

          <div className="pt-1.5 mt-1.5 border-t border-[var(--glass-border)]">
            <label className="flex items-center gap-2 text-xs text-[var(--text-primary)] cursor-pointer">
              <input
                type="checkbox"
                checked={includeUngrouped}
                onChange={(e) => onChangeIncludeUngrouped(e.target.checked)}
                className="rounded accent-brand-lime"
              />
              <span className="font-medium">
                {t('settings.includeUngroupedOption', 'Include Ungrouped Appliances')}
              </span>
            </label>
          </div>
        </div>
      )}
    </div>
  );

  const renderMailDeliveryControls = (
    emailValue: string,
    checked: boolean,
    onToggle: (next: boolean) => void,
    label: string,
    avail: EmailAvailability | null,
    selectedSource: 'owner' | 'tenant',
    onSelectSource: (src: 'owner' | 'tenant') => void
  ) => {
    const canSend = Boolean(avail?.can_send && emailValue.trim());
    return (
      <div className="p-3 rounded-xl bg-[var(--input-bg)] border border-[var(--glass-border)] space-y-2.5">
        <label
          className={`flex items-start gap-2.5 text-xs ${
            canSend ? 'text-[var(--text-primary)] cursor-pointer' : 'text-[var(--text-secondary)] opacity-60 cursor-not-allowed'
          }`}
        >
          <input
            type="checkbox"
            checked={canSend && checked}
            disabled={!canSend}
            onChange={(e) => onToggle(e.target.checked)}
            className="mt-0.5 rounded accent-brand-lime"
          />
          <span className="font-medium leading-snug">{label}</span>
        </label>

        {!avail?.can_send ? (
          <p className="text-[11px] text-[var(--text-secondary)] leading-snug">
            {isSuperadmin
              ? t(
                  'settings.email.noSmtpOwnerOrTenantHint',
                  'Neither Owner nor Tenant SMTP is enabled in Settings -> Email & SMTP.'
                )
              : t(
                  'settings.email.noSmtpTenantHint',
                  'SMTP not configured for this tenant. Enable it in Settings -> Email & SMTP.'
                )}
          </p>
        ) : !emailValue.trim() ? (
          <p className="text-[11px] text-[var(--text-secondary)] leading-snug">
            {t('settings.email.enterEmailFirstHint', 'Enter an email address above to enable email delivery.')}
          </p>
        ) : (
          isSuperadmin && (
            <div className="pt-1 border-t border-[var(--glass-border)] space-y-1">
              <label className="block text-[10px] font-bold uppercase tracking-wider text-[var(--text-secondary)]">
                {t('settings.email.sourceLabel', 'SMTP Dispatch Server')}
              </label>
              <select
                value={selectedSource}
                onChange={(e) => onSelectSource(e.target.value as 'owner' | 'tenant')}
                className="w-full bg-[var(--bg-card)] border border-[var(--glass-border)] rounded-lg px-2.5 py-1.5 text-xs text-[var(--text-primary)] font-mono cursor-pointer"
              >
                <option value="tenant" disabled={!avail.tenant_enabled}>
                  {t('settings.email.sourceTenantOption', {
                    defaultValue: 'Tenant SMTP ({{sender}})',
                    sender: avail.tenant_enabled ? avail.tenant_sender || 'enabled' : 'disabled',
                  })}
                </option>
                <option value="owner" disabled={!avail.owner_enabled}>
                  {t('settings.email.sourceOwnerOption', {
                    defaultValue: 'Platform Owner SMTP ({{sender}})',
                    sender: avail.owner_enabled ? avail.owner_sender || 'enabled' : 'disabled',
                  })}
                </option>
              </select>
            </div>
          )
        )}
      </div>
    );
  };

  if (isLoading) {
    return (
      <div className="py-12 text-center text-xs font-mono text-[var(--text-secondary)]">
        {t('common.loading', 'Loading users...')}
      </div>
    );
  }

  return (
    <div className="space-y-6 max-w-4xl">
      {/* ── Header & Action Controls ── */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h3 className="text-sm font-bold text-[var(--text-primary)]">
            {t('settings.usersTitle', 'User Accounts & Access Control')}
          </h3>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            {t('settings.usersSubtitle', 'Manage system operators, tenant administrators, and group access scopes.')}
          </p>
        </div>

        <button
          onClick={() => {
            if (isSuperadmin && realOrgs.length === 0) {
              alert(t('settings.noTenantsConfiguredDesc', 'Please create a tenant in the Tenants tab before provisioning users.'));
              return;
            }
            setErrorMsg(null);
            setNewUsername('');
            setNewPassword('');
            setNewEmail('');
            setSendWelcomeEmail(false);
            setSelectedGroupIds([]);
            setNewRole('group_operator');
            setModalOrgId(selectedOrgId && selectedOrgId !== defaultOrgId ? selectedOrgId : (realOrgs[0]?.id ?? 0));
            setShowCreateModal(true);
          }}
          disabled={isSuperadmin && realOrgs.length === 0}
          className="flex items-center gap-2 px-3.5 py-1.5 rounded-xl bg-brand-lime text-black font-bold text-xs tracking-wide hover:bg-brand-lime/90 transition-all shadow-sm cursor-pointer self-start sm:self-auto disabled:opacity-40 disabled:cursor-not-allowed"
        >
          <PlusIcon size={16} />
          <span>{t('settings.createUserBtn', 'Create User')}</span>
        </button>
      </div>

      {mailBanner && (
        <div
          className={`flex items-center justify-between gap-3 p-3 rounded-xl border text-xs font-mono ${
            mailBanner.type === 'success'
              ? 'bg-brand-lime/10 border-brand-lime/30 text-brand-lime'
              : 'bg-amber-500/10 border-amber-500/30 text-amber-400'
          }`}
        >
          <span>{mailBanner.type === 'success' ? '✓ ' : '⚠️ '}{mailBanner.text}</span>
          <button
            type="button"
            onClick={() => setMailBanner(null)}
            className="text-xs opacity-70 hover:opacity-100 cursor-pointer"
          >
            ✕
          </button>
        </div>
      )}

      {/* ── Search & Role Filters ── */}
      <div className="flex flex-col sm:flex-row items-center gap-3 bg-[var(--bg-card)] border border-[var(--glass-border)] rounded-2xl p-2.5 shadow-sm">
        <div className="relative flex-1 w-full">
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder={t('settings.searchUsersPlaceholder', 'Filter users by username or tenant...')}
            className="w-full bg-[var(--input-bg)] border border-[var(--glass-border)] rounded-xl px-3 py-1.5 text-xs text-[var(--text-primary)] placeholder-[var(--text-secondary)]/50 focus:outline-none focus:ring-1 focus:ring-brand-lime font-mono"
          />
          {searchQuery && (
            <button
              onClick={() => setSearchQuery('')}
              className="absolute right-2.5 top-1/2 -translate-y-1/2 text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
            >
              ✕
            </button>
          )}
        </div>

        <div className="flex items-center gap-1 self-stretch sm:self-auto justify-end">
          <button
            onClick={() => setRoleFilter('all')}
            className={`px-3 py-1.5 rounded-xl text-xs font-medium transition-all cursor-pointer ${
              roleFilter === 'all'
                ? 'bg-brand-lime text-black font-bold shadow-sm'
                : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-white/5'
            }`}
          >
            {t('settings.allRoles', 'All Roles')}
          </button>
          <button
            onClick={() => setRoleFilter('admins')}
            className={`px-3 py-1.5 rounded-xl text-xs font-medium transition-all cursor-pointer ${
              roleFilter === 'admins'
                ? 'bg-brand-lime text-black font-bold shadow-sm'
                : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-white/5'
            }`}
          >
            {t('settings.adminsOnly', 'Administrators')}
          </button>
          <button
            onClick={() => setRoleFilter('operators')}
            className={`px-3 py-1.5 rounded-xl text-xs font-medium transition-all cursor-pointer ${
              roleFilter === 'operators'
                ? 'bg-brand-lime text-black font-bold shadow-sm'
                : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-white/5'
            }`}
          >
            {t('settings.operatorsOnly', 'Operators')}
          </button>
        </div>
      </div>

      {/* ── Content Sections ── */}
      {isSuperadmin && realOrgs.length === 0 ? (
        /* Empty State: Superadmin with No Real Tenants Configured */
        <div className="py-12 px-6 text-center border border-dashed border-[var(--glass-border)] rounded-2xl bg-[var(--bg-card)]/50 space-y-3">
          <div className="w-12 h-12 mx-auto rounded-2xl bg-white/5 border border-[var(--glass-border)] flex items-center justify-center text-[var(--text-secondary)]">
            <UsersIcon size={24} />
          </div>
          <h4 className="text-sm font-bold text-[var(--text-primary)]">
            {t('settings.noTenantsConfiguredTitle', 'No Tenant Organizations Configured')}
          </h4>
          <p className="text-xs text-[var(--text-secondary)] max-w-md mx-auto">
            {t('settings.noTenantsConfiguredDesc', 'User accounts belong to tenant organizations (for Tenant Administrators and Operators). As Superadmin, you operate standalone. Create a tenant in the Tenants tab to start delegating access.')}
          </p>
        </div>
      ) : filteredUsers.length === 0 ? (
        <div className="py-12 text-center text-xs font-mono text-[var(--text-secondary)] border border-dashed border-[var(--glass-border)] rounded-2xl">
          {t('settings.noUsersFound', 'No users found matching current filters.')}
        </div>
      ) : isSuperadmin && (!selectedOrgId || selectedOrgId === defaultOrgId) ? (
        /* Superadmin viewing All Tenants: Hierarchical View grouped strictly by Real Tenants */
        <div className="space-y-8">
          {realOrgs.map((org) => {
            const orgUsers = filteredUsers.filter((u) => u.org_id === org.id);
            if (orgUsers.length === 0 && searchQuery.trim()) return null;

            const orgAdmins = orgUsers.filter((u) => u.role === 'org_admin');
            const orgOperators = orgUsers.filter((u) => u.role === 'group_operator');

            return (
              <div key={org.id} className="space-y-4 pt-2">
                <div className="flex items-center justify-between pb-2 border-b border-[var(--glass-border)]">
                  <div className="flex items-center gap-2">
                    <span className="text-brand-lime text-sm">🏢</span>
                    <h4 className="text-xs font-bold uppercase tracking-wider text-[var(--text-primary)] font-mono">
                      {org.name}
                    </h4>
                    <span className="text-[10px] font-mono text-[var(--text-secondary)]">({org.slug})</span>
                  </div>
                  <span className="px-2 py-0.5 rounded-md text-[10px] font-mono bg-white/5 text-[var(--text-secondary)] border border-[var(--glass-border)]">
                    {orgUsers.length} {orgUsers.length === 1 ? t('settings.user', 'user') : t('settings.users', 'users')}
                  </span>
                </div>

                {orgUsers.length === 0 ? (
                  <div className="py-6 text-center text-xs font-mono text-[var(--text-secondary)] border border-dashed border-[var(--glass-border)] rounded-xl">
                    {t('settings.noUsersInTenant', 'No users registered in this tenant.')}
                  </div>
                ) : (
                  <div className="space-y-5 pl-2">
                    {/* Tenant Administrators Sub-section */}
                    {orgAdmins.length > 0 && (
                      <div className="space-y-2.5">
                        <div className="flex items-center gap-2 text-[11px] font-mono font-bold text-[var(--text-secondary)]">
                          <span>🛡️</span>
                          <span>{t('settings.tenantAdmins', 'Tenant Administrators')}</span>
                          <span className="text-[10px] font-normal text-[var(--text-secondary)]/60">
                            ({orgAdmins.length})
                          </span>
                        </div>
                        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                          {orgAdmins.map(renderUserCard)}
                        </div>
                      </div>
                    )}

                    {/* Operators & Cluster Scopes Sub-section */}
                    {orgOperators.length > 0 && (
                      <div className="space-y-2.5">
                        <div className="flex items-center gap-2 text-[11px] font-mono font-bold text-[var(--text-secondary)]">
                          <span>👷</span>
                          <span>{t('settings.operatorsTitle', 'Operators & Cluster Scopes')}</span>
                          <span className="text-[10px] font-normal text-[var(--text-secondary)]/60">
                            ({orgOperators.length})
                          </span>
                        </div>
                        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                          {orgOperators.map(renderUserCard)}
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      ) : (
        /* Scoped Tenant View: Partitioned into Admins and Operators for the Active Tenant */
        <div className="space-y-6">
          {(() => {
            const tenantAdmins = filteredUsers.filter((u) => u.role === 'org_admin');
            const tenantOperators = filteredUsers.filter((u) => u.role === 'group_operator');

            return (
              <>
                {tenantAdmins.length > 0 && (
                  <div className="space-y-3">
                    <div className="flex items-center justify-between pb-2 border-b border-[var(--glass-border)]">
                      <div className="flex items-center gap-2">
                        <span className="text-brand-lime text-sm">🛡️</span>
                        <h4 className="text-xs font-bold uppercase tracking-wider text-[var(--text-primary)] font-mono">
                          {t('settings.tenantAdmins', 'Tenant Administrators')}
                        </h4>
                      </div>
                      <span className="px-2 py-0.5 rounded-md text-[10px] font-mono bg-brand-lime/10 text-brand-lime border border-brand-lime/25">
                        {tenantAdmins.length}
                      </span>
                    </div>
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                      {tenantAdmins.map(renderUserCard)}
                    </div>
                  </div>
                )}

                {tenantOperators.length > 0 && (
                  <div className="space-y-3">
                    <div className="flex items-center justify-between pb-2 border-b border-[var(--glass-border)]">
                      <div className="flex items-center gap-2">
                        <span className="text-brand-lime text-sm">👷</span>
                        <h4 className="text-xs font-bold uppercase tracking-wider text-[var(--text-primary)] font-mono">
                          {t('settings.operatorsTitle', 'Operators & Cluster Scopes')}
                        </h4>
                      </div>
                      <span className="px-2 py-0.5 rounded-md text-[10px] font-mono bg-white/5 text-[var(--text-secondary)] border border-[var(--glass-border)]">
                        {tenantOperators.length}
                      </span>
                    </div>
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                      {tenantOperators.map(renderUserCard)}
                    </div>
                  </div>
                )}
              </>
            );
          })()}
        </div>
      )}

      {/* ── Edit User Modal ── */}
      {editingUser && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/80 backdrop-blur-sm overflow-y-auto">
          <div className="bg-[var(--bg-card)] border border-[var(--glass-border)] rounded-2xl w-full max-w-md p-6 shadow-2xl relative my-auto">
            <button
              onClick={() => setEditingUser(null)}
              className="absolute top-4 right-4 text-[var(--text-secondary)] hover:text-[var(--text-primary)] text-sm cursor-pointer"
            >
              ✕
            </button>
            <h3 className="text-base font-bold text-[var(--text-primary)] mb-1">
              {t('settings.editUserTitle', 'Edit User Account')}
            </h3>
            <p className="text-xs text-[var(--text-secondary)] mb-4 font-mono">
              user: <span className="text-brand-lime font-bold">{editingUser.username}</span>
            </p>

            {editErrorMsg && (
              <div className="p-3 mb-4 rounded-xl bg-red-500/10 border border-red-500/30 text-red-400 text-xs">
                {editErrorMsg}
              </div>
            )}

            <form onSubmit={handleUpdateUser} autoComplete="off" className="space-y-4">
              {isSuperadmin && realOrgs.length > 0 && (
                <div>
                  <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">
                    {t('settings.assignTenant', 'Tenant Organization')}
                  </label>
                  <select
                    value={editOrgId}
                    onChange={(e) => {
                      setEditOrgId(Number(e.target.value));
                      setEditSelectedGroupIds([]);
                    }}
                    className="w-full bg-[var(--input-bg)] border border-[var(--glass-border)] rounded-xl px-3 py-2 text-xs text-[var(--text-primary)] focus:outline-none focus:ring-1 focus:ring-brand-lime cursor-pointer font-mono"
                  >
                    {realOrgs.map((o) => (
                      <option key={o.id} value={o.id} className="bg-[#18181b] text-white">
                        {o.name} ({o.slug})
                      </option>
                    ))}
                  </select>
                </div>
              )}

              <div>
                <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5 font-mono">
                  {t('settings.username', 'Username')}
                </label>
                <div className="flex items-center">
                  {editUsePrefix && editOrgSlug && (
                    <span className="inline-flex items-center px-3 py-2 rounded-l-xl border border-r-0 border-[var(--glass-border)] bg-white/5 text-brand-lime font-mono font-bold text-xs select-none">
                      {editOrgSlug}_
                    </span>
                  )}
                  <input
                    type="text"
                    name="edit_user_name_input"
                    autoComplete="off"
                    value={editRawUsername}
                    onChange={(e) => setEditRawUsername(e.target.value.toLowerCase().replace(/[^\w-]/g, ''))}
                    placeholder="username"
                    className={`flex-1 bg-[var(--input-bg)] border border-[var(--glass-border)] ${
                      editUsePrefix && editOrgSlug ? 'rounded-r-xl' : 'rounded-xl'
                    } px-3 py-2 text-xs text-[var(--text-primary)] focus:outline-none focus:ring-1 focus:ring-brand-lime font-mono`}
                  />
                </div>
                {editUsePrefix && editOrgSlug && (
                  <span className="text-[10px] text-[var(--text-secondary)] mt-1 block">
                    Login ID: <code className="text-brand-lime font-mono font-bold">{editOrgSlug}_{editRawUsername || 'username'}</code>
                  </span>
                )}
              </div>

              <div>
                <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">
                  {t('settings.role', 'User Role')}
                </label>
                <select
                  value={editRole}
                  onChange={(e) => setEditRole(e.target.value as UserRole)}
                  className="w-full bg-[var(--input-bg)] border border-[var(--glass-border)] rounded-xl px-3 py-2 text-xs text-[var(--text-primary)] focus:outline-none focus:ring-1 focus:ring-brand-lime cursor-pointer"
                >
                  <option value="group_operator" className="bg-[#18181b] text-white">
                    Operator (View & Connect to Appliances)
                  </option>
                  <option value="org_admin" className="bg-[#18181b] text-white">
                    Tenant Admin (Manage Groups & Users in Tenant)
                  </option>
                </select>
              </div>

              <div>
                <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">
                  {t('settings.newPasswordOptional', 'New Password (leave blank to keep current)')}
                </label>
                <div className="relative">
                  <input
                    type={showEditPassword ? 'text' : 'password'}
                    name="edit_user_pwd"
                    autoComplete="new-password"
                    value={editPassword}
                    onChange={(e) => setEditPassword(e.target.value)}
                    placeholder="••••••••••••"
                    className="w-full bg-[var(--input-bg)] border border-[var(--glass-border)] rounded-xl px-3 py-2 pr-10 text-xs text-[var(--text-primary)] focus:outline-none focus:ring-1 focus:ring-brand-lime font-mono"
                  />
                  <button
                    type="button"
                    onClick={() => setShowEditPassword((v) => !v)}
                    className="absolute right-2.5 top-1/2 -translate-y-1/2 text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
                    title={showEditPassword ? t('common.hide', 'Hide') : t('common.show', 'Show')}
                  >
                    {showEditPassword ? '🙈' : '👁️'}
                  </button>
                </div>
              </div>

              <div>
                <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">
                  {t('settings.email.userEmailLabel', 'Notification Email (Optional)')}
                </label>
                <input
                  type="email"
                  name="edit_user_email"
                  autoComplete="off"
                  value={editEmail}
                  onChange={(e) => setEditEmail(e.target.value)}
                  placeholder={t('settings.email.userEmailPlaceholder', 'operator@example.com')}
                  className="w-full bg-[var(--input-bg)] border border-[var(--glass-border)] rounded-xl px-3 py-2 text-xs text-[var(--text-primary)] focus:outline-none focus:ring-1 focus:ring-brand-lime font-mono"
                />
              </div>

              {editRole === 'group_operator' &&
                renderOperatorScopeSelector(
                  editGroupsList,
                  editSelectedGroupIds,
                  setEditSelectedGroupIds,
                  editAllGroupsAccess,
                  setEditAllGroupsAccess,
                  editIncludeUngrouped,
                  setEditIncludeUngrouped
                )}

              {renderMailDeliveryControls(
                editEmail,
                sendUpdateEmail,
                setSendUpdateEmail,
                t('settings.email.sendUpdateCheck', 'Notify user by email about account / credential changes'),
                editMailAvail,
                editMailSource,
                setEditMailSource
              )}

              <div className="flex items-center justify-end gap-3 pt-3">
                <button
                  type="button"
                  onClick={() => setEditingUser(null)}
                  className="px-4 py-2 rounded-xl bg-white/5 text-[var(--text-secondary)] hover:text-[var(--text-primary)] text-xs cursor-pointer"
                >
                  {t('common.cancel', 'Cancel')}
                </button>
                <button
                  type="submit"
                  disabled={isUpdatingUser}
                  className="px-4 py-2 rounded-xl bg-brand-lime text-black font-bold text-xs hover:bg-brand-lime/90 transition-all cursor-pointer disabled:opacity-50"
                >
                  {isUpdatingUser ? t('common.saving', 'Saving...') : t('common.save', 'Save Changes')}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* ── Create User Modal ── */}
      {showCreateModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/80 backdrop-blur-sm overflow-y-auto">
          <div className="bg-[var(--bg-card)] border border-[var(--glass-border)] rounded-2xl w-full max-w-md p-6 shadow-2xl relative my-auto">
            <button
              onClick={() => setShowCreateModal(false)}
              className="absolute top-4 right-4 text-[var(--text-secondary)] hover:text-[var(--text-primary)] text-sm cursor-pointer"
            >
              ✕
            </button>
            <h3 className="text-base font-bold text-[var(--text-primary)] mb-1">
              {t('settings.newUserTitle', 'Create User Account')}
            </h3>
            <p className="text-xs text-[var(--text-secondary)] mb-4">
              {t('settings.newUserDesc', 'Provision operator or tenant admin credentials.')}
            </p>

            {errorMsg && (
              <div className="p-3 mb-4 rounded-xl bg-red-500/10 border border-red-500/30 text-red-400 text-xs">
                {errorMsg}
              </div>
            )}

            <form onSubmit={handleCreateUser} autoComplete="off" className="space-y-4">
              {/* Tenant selector inside modal for superadmin */}
              {isSuperadmin && realOrgs.length > 0 && (
                <div>
                  <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">
                    {t('settings.assignTenant', 'Tenant Organization')}
                  </label>
                  <select
                    value={modalOrgId}
                    onChange={(e) => {
                      setModalOrgId(Number(e.target.value));
                      setSelectedGroupIds([]);
                    }}
                    className="w-full bg-[var(--input-bg)] border border-[var(--glass-border)] rounded-xl px-3 py-2 text-xs text-[var(--text-primary)] focus:outline-none focus:ring-1 focus:ring-brand-lime cursor-pointer font-mono"
                  >
                    {realOrgs.map((o) => (
                      <option key={o.id} value={o.id} className="bg-[#18181b] text-white">
                        {o.name} ({o.slug})
                      </option>
                    ))}
                  </select>
                </div>
              )}

              <div>
                <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5 font-mono">
                  {t('settings.username', 'Username')}
                </label>
                <div className="flex items-center">
                  {targetOrgSlug && (
                    <span className="inline-flex items-center px-3 py-2 rounded-l-xl border border-r-0 border-[var(--glass-border)] bg-white/5 text-brand-lime font-mono font-bold text-xs select-none">
                      {targetOrgSlug}_
                    </span>
                  )}
                  <input
                    type="text"
                    name="create_user_name_unique"
                    autoComplete="off"
                    value={newUsername}
                    onChange={(e) => setNewUsername(e.target.value.toLowerCase().replace(/[^\w-]/g, ''))}
                    placeholder="operador"
                    className={`flex-1 bg-[var(--input-bg)] border border-[var(--glass-border)] ${
                      targetOrgSlug ? 'rounded-r-xl' : 'rounded-xl'
                    } px-3 py-2 text-xs text-[var(--text-primary)] focus:outline-none focus:ring-1 focus:ring-brand-lime font-mono`}
                  />
                </div>
                {targetOrgSlug && (
                  <span className="text-[10px] text-[var(--text-secondary)] mt-1 block">
                    Login ID: <code className="text-brand-lime font-mono font-bold">{targetOrgSlug}_{newUsername || 'username'}</code>
                  </span>
                )}
              </div>

              <div>
                <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">
                  {t('settings.password', 'Password')}
                </label>
                <input
                  type="password"
                  name="create_user_pass_unique"
                  autoComplete="new-password"
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  placeholder="••••••••••••"
                  className="w-full bg-[var(--input-bg)] border border-[var(--glass-border)] rounded-xl px-3 py-2 text-xs text-[var(--text-primary)] focus:outline-none focus:ring-1 focus:ring-brand-lime font-mono"
                />
              </div>

              <div>
                <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">
                  {t('settings.role', 'User Role')}
                </label>
                <select
                  value={newRole}
                  onChange={(e) => setNewRole(e.target.value as UserRole)}
                  className="w-full bg-[var(--input-bg)] border border-[var(--glass-border)] rounded-xl px-3 py-2 text-xs text-[var(--text-primary)] focus:outline-none focus:ring-1 focus:ring-brand-lime cursor-pointer"
                >
                  <option value="group_operator" className="bg-[#18181b] text-white">
                    Operator (View & Connect to Appliances)
                  </option>
                  <option value="org_admin" className="bg-[#18181b] text-white">
                    Tenant Admin (Manage Groups & Users in Tenant)
                  </option>
                </select>
              </div>

              <div>
                <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1.5">
                  {t('settings.email.userEmailLabel', 'Notification Email (Optional)')}
                </label>
                <input
                  type="email"
                  name="create_user_email"
                  autoComplete="off"
                  value={newEmail}
                  onChange={(e) => setNewEmail(e.target.value)}
                  placeholder={t('settings.email.userEmailPlaceholder', 'operator@example.com')}
                  className="w-full bg-[var(--input-bg)] border border-[var(--glass-border)] rounded-xl px-3 py-2 text-xs text-[var(--text-primary)] focus:outline-none focus:ring-1 focus:ring-brand-lime font-mono"
                />
              </div>

              {newRole === 'group_operator' &&
                renderOperatorScopeSelector(
                  modalGroups,
                  selectedGroupIds,
                  setSelectedGroupIds,
                  newAllGroupsAccess,
                  setNewAllGroupsAccess,
                  newIncludeUngrouped,
                  setNewIncludeUngrouped
                )}

              {renderMailDeliveryControls(
                newEmail,
                sendWelcomeEmail,
                setSendWelcomeEmail,
                t('settings.email.sendWelcomeCheck', 'Send welcome email with login credentials'),
                createMailAvail,
                createMailSource,
                setCreateMailSource
              )}

              <div className="flex items-center justify-end gap-3 pt-3">
                <button
                  type="button"
                  onClick={() => setShowCreateModal(false)}
                  className="px-4 py-2 rounded-xl bg-white/5 text-[var(--text-secondary)] hover:text-[var(--text-primary)] text-xs cursor-pointer"
                >
                  {t('common.cancel', 'Cancel')}
                </button>
                <button
                  type="submit"
                  disabled={isCreating}
                  className="px-4 py-2 rounded-xl bg-brand-lime text-black font-bold text-xs hover:bg-brand-lime/90 transition-all cursor-pointer disabled:opacity-50"
                >
                  {isCreating ? t('common.creating', 'Creating...') : t('common.create', 'Create User')}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* ── Send Access Info Email Modal ── */}
      {resendUser && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/80 backdrop-blur-sm">
          <div className="bg-[var(--bg-card)] border border-[var(--glass-border)] rounded-2xl w-full max-w-md p-6 shadow-2xl relative">
            <button
              onClick={() => setResendUser(null)}
              className="absolute top-4 right-4 text-[var(--text-secondary)] hover:text-[var(--text-primary)] text-sm cursor-pointer"
            >
              ✕
            </button>
            <h3 className="text-base font-bold text-[var(--text-primary)] mb-1 flex items-center gap-2">
              <MailIcon size={16} className="text-brand-lime" />
              <span>{t('settings.email.sendAccessTitle', 'Send Access Info Email')}</span>
            </h3>
            <p className="text-xs text-[var(--text-secondary)] mb-4">
              {t('settings.email.sendAccessDesc', {
                defaultValue: 'Send portal URL, username, tenant, and role instructions to {{username}} ({{email}}).',
                username: resendUser.username,
                email: resendUser.email || '',
              })}
            </p>

            {resendErrorMsg && (
              <div className="p-3 mb-4 rounded-xl bg-red-500/10 border border-red-500/30 text-red-400 text-xs">
                {resendErrorMsg}
              </div>
            )}

            <form onSubmit={handleConfirmResendAccess} className="space-y-4">
              {!resendMailAvail?.can_send ? (
                <div className="p-3 rounded-xl bg-amber-500/10 border border-amber-500/30 text-amber-400 text-xs">
                  {isSuperadmin
                    ? t('settings.email.noSmtpOwnerOrTenantHint', 'Neither Owner nor Tenant SMTP is enabled in Settings -> Email & SMTP.')
                    : t('settings.email.noSmtpTenantHint', 'SMTP not configured for this tenant. Enable it in Settings -> Email & SMTP.')}
                </div>
              ) : isSuperadmin ? (
                <div className="space-y-1.5">
                  <label className="block text-xs font-medium text-[var(--text-secondary)]">
                    {t('settings.email.sourceLabel', 'SMTP Dispatch Server')}
                  </label>
                  <select
                    value={resendMailSource}
                    onChange={(e) => setResendMailSource(e.target.value as 'owner' | 'tenant')}
                    className="w-full bg-[var(--input-bg)] border border-[var(--glass-border)] rounded-xl px-3 py-2 text-xs text-[var(--text-primary)] font-mono cursor-pointer"
                  >
                    <option value="tenant" disabled={!resendMailAvail.tenant_enabled}>
                      {t('settings.email.sourceTenantOption', {
                        defaultValue: 'Tenant SMTP ({{sender}})',
                        sender: resendMailAvail.tenant_enabled ? resendMailAvail.tenant_sender || 'enabled' : 'disabled',
                      })}
                    </option>
                    <option value="owner" disabled={!resendMailAvail.owner_enabled}>
                      {t('settings.email.sourceOwnerOption', {
                        defaultValue: 'Platform Owner SMTP ({{sender}})',
                        sender: resendMailAvail.owner_enabled ? resendMailAvail.owner_sender || 'enabled' : 'disabled',
                      })}
                    </option>
                  </select>
                </div>
              ) : null}

              <div className="flex items-center justify-end gap-3 pt-2">
                <button
                  type="button"
                  onClick={() => setResendUser(null)}
                  className="px-4 py-2 rounded-xl bg-white/5 text-[var(--text-secondary)] hover:text-[var(--text-primary)] text-xs cursor-pointer"
                >
                  {t('common.cancel', 'Cancel')}
                </button>
                <button
                  type="submit"
                  disabled={isSendingAccessEmail || !resendMailAvail?.can_send}
                  className="px-4 py-2 rounded-xl bg-brand-lime text-black font-bold text-xs hover:bg-brand-lime/90 transition-all cursor-pointer disabled:opacity-40"
                >
                  {isSendingAccessEmail
                    ? t('settings.email.sending', 'Sending Email...')
                    : t('settings.email.sendAccessBtn', 'Send Access Email')}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
