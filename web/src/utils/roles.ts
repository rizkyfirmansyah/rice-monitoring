import type { PlatformUser, UserRoleType } from '@/types/roles';
import { ROLE_OPTIONS } from '@/types/roles';
import { loadAdministrators, saveAdministrators } from './auth';

const createId = () => {
  if (typeof crypto !== 'undefined' && crypto.randomUUID) {
    return crypto.randomUUID();
  }
  return `user-${Date.now()}-${Math.random().toString(36).slice(2, 9)}`;
};

export const createUserId = () => createId();

export const normalizeUser = (raw: Partial<PlatformUser> & { username: string; password: string }): PlatformUser => {
  const role: UserRoleType = raw.role === 'analyst' ? 'analyst' : 'administrator';

  return {
    id: raw.id || createId(),
    username: raw.username,
    roleName: raw.roleName || ROLE_OPTIONS[role].defaultRoleName,
    role,
    password: raw.password,
    updatedAt: raw.updatedAt || new Date().toISOString(),
    isSystem: raw.isSystem ?? raw.id === 'default',
  };
};

export const loadUsers = (): PlatformUser[] => {
  return loadAdministrators().map((user) => normalizeUser(user));
};

export const saveUsers = (users: PlatformUser[]) => {
  saveAdministrators(users);
};

export const duplicateUser = (user: PlatformUser, existingUsernames: string[]): PlatformUser => {
  const baseUsername = `${user.username}_copy`;
  let username = baseUsername;
  let counter = 2;

  while (existingUsernames.includes(username)) {
    username = `${baseUsername}${counter}`;
    counter += 1;
  }

  return {
    ...user,
    id: createId(),
    username,
    isSystem: false,
    updatedAt: new Date().toISOString(),
  };
};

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

export const getRoleLabel = (role: UserRoleType): string => ROLE_OPTIONS[role].label;

export const canAccessFullConfig = (role: UserRoleType): boolean => role === 'administrator';
