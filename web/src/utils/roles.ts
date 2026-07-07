import type { AdminUser, Role } from '@/types/roles';
import { loadAdministrators, saveAdministrators } from './auth';

const ROLES_KEY = 'rice_monitoring_roles';

const createId = () => {
  if (typeof crypto !== 'undefined' && crypto.randomUUID) {
    return crypto.randomUUID();
  }
  return `role-${Date.now()}-${Math.random().toString(36).slice(2, 9)}`;
};

const buildDefaultRoles = (users: AdminUser[]): Role[] => {
  const now = new Date().toISOString();
  return [
    {
      id: 'administrator',
      name: 'Administrator',
      description: 'Full system access',
      isSystem: true,
      assignedUserIds: users.map((user) => user.id),
      updatedAt: now,
    },
    {
      id: 'analyst',
      name: 'Analyst',
      description: 'Analysis access',
      isSystem: true,
      assignedUserIds: [],
      updatedAt: now,
    },
  ];
};

export const loadRoles = (): Role[] => {
  const users = loadAdministrators();
  const stored = localStorage.getItem(ROLES_KEY);

  if (!stored) {
    const defaults = buildDefaultRoles(users);
    saveRoles(defaults);
    return defaults;
  }

  try {
    const parsed = JSON.parse(stored) as Role[];
    if (!Array.isArray(parsed) || parsed.length === 0) {
      const defaults = buildDefaultRoles(users);
      saveRoles(defaults);
      return defaults;
    }
    return parsed;
  } catch (error) {
    console.error('Failed to parse roles', error);
    const defaults = buildDefaultRoles(users);
    saveRoles(defaults);
    return defaults;
  }
};

export const saveRoles = (roles: Role[]) => {
  localStorage.setItem(ROLES_KEY, JSON.stringify(roles));
};

export const loadUsers = (): AdminUser[] => loadAdministrators();

export const saveUsers = (users: AdminUser[]) => {
  saveAdministrators(users);
};

export const createRoleId = () => createId();

export const formatUpdatedAt = (isoDate: string): string => {
  const date = new Date(isoDate);
  if (Number.isNaN(date.getTime())) return '—';

  const now = new Date();
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const startOfDate = new Date(date.getFullYear(), date.getMonth(), date.getDate());
  const diffDays = Math.round((startOfToday.getTime() - startOfDate.getTime()) / (1000 * 60 * 60 * 24));

  if (diffDays === 0) return 'Today';
  if (diffDays === 1) return 'Yesterday';

  return date.toLocaleDateString(undefined, {
    month: 'short',
    day: 'numeric',
    year: date.getFullYear() !== now.getFullYear() ? 'numeric' : undefined,
  });
};

export const formatUserCount = (count: number): string => {
  return count === 1 ? '1 User' : `${count} Users`;
};

export const duplicateRole = (role: Role): Role => ({
  ...role,
  id: createId(),
  name: `${role.name} (Copy)`,
  isSystem: false,
  updatedAt: new Date().toISOString(),
});
