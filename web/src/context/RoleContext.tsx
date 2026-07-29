import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import type { UserRoleType } from '@/types/roles';
import { canAccessFullConfig } from '@/utils/roles';
import { getLoggedInUser } from '@/utils/auth';

type AppTab = 'ops' | 'models' | 'validation' | 'admin';

type RoleContextValue = {
  /** Account role from the active login (analyst | administrator). */
  role: UserRoleType;
  roleName: string | null;
  isAdmin: boolean;
  activeTab: AppTab;
  setActiveTab: (tab: AppTab) => void;
  username: string | null;
  /** Re-read role/username from the logged-in session. */
  syncFromAuth: () => void;
};

const RoleContext = createContext<RoleContextValue | null>(null);

const readAuthSnapshot = () => {
  const user = getLoggedInUser();
  return {
    role: (user?.role === 'analyst' ? 'analyst' : 'administrator') as UserRoleType,
    roleName: user?.roleName ?? null,
    username: user?.username ?? null,
  };
};

export function RoleProvider({ children }: { children: React.ReactNode }) {
  const initial = readAuthSnapshot();
  const [role, setRole] = useState<UserRoleType>(initial.role);
  const [roleName, setRoleName] = useState<string | null>(initial.roleName);
  const [activeTab, setActiveTabState] = useState<AppTab>('ops');
  const [username, setUsername] = useState<string | null>(initial.username);

  const syncFromAuth = useCallback(() => {
    const next = readAuthSnapshot();
    setRole(next.role);
    setRoleName(next.roleName);
    setUsername(next.username);
    if (!canAccessFullConfig(next.role)) {
      setActiveTabState((prev) => (prev === 'admin' ? 'ops' : prev));
    }
  }, []);

  const setActiveTab = useCallback(
    (tab: AppTab) => {
      if (tab === 'admin' && !canAccessFullConfig(role)) return;
      setActiveTabState(tab);
    },
    [role],
  );

  useEffect(() => {
    if (!canAccessFullConfig(role) && activeTab === 'admin') {
      setActiveTabState('ops');
    }
  }, [role, activeTab]);

  const value = useMemo(
    () => ({
      role,
      roleName,
      isAdmin: canAccessFullConfig(role),
      activeTab,
      setActiveTab,
      username,
      syncFromAuth,
    }),
    [role, roleName, activeTab, setActiveTab, username, syncFromAuth],
  );

  return <RoleContext.Provider value={value}>{children}</RoleContext.Provider>;
}

export function useRole() {
  const ctx = useContext(RoleContext);
  if (!ctx) {
    throw new Error('useRole must be used within RoleProvider');
  }
  return ctx;
}
