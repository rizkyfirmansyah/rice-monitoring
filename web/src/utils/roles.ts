import type { PlatformUser, UserRoleType } from '@/types/roles';
import { ROLE_OPTIONS } from '@/types/roles';
import { API_BASE_URL } from '@/components/ConfigManager/utils';

const apiUrl = (path: string) => `${API_BASE_URL || ''}${path}`;

const createId = () => {
  if (typeof crypto !== 'undefined' && crypto.randomUUID) {
    return crypto.randomUUID();
  }
  return `user-${Date.now()}-${Math.random().toString(36).slice(2, 9)}`;
};

export const createUserId = () => createId();

function messageFromBody(data: any, fallback: string): string {
  const detail = data?.detail;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) return detail.map((d: any) => d?.msg || String(d)).join(', ');
  if (data?.message) return String(data.message);
  return fallback;
}

async function readJson(resp: Response): Promise<any> {
  try {
    return await resp.json();
  } catch {
    return null;
  }
}

export const normalizeUser = (
  raw: Partial<PlatformUser> & { username: string; password?: string },
): PlatformUser => {
  const role: UserRoleType = raw.role === 'analyst' ? 'analyst' : 'administrator';

  return {
    id: raw.id || createId(),
    username: raw.username,
    roleName: raw.roleName || ROLE_OPTIONS[role].defaultRoleName,
    role,
    password: raw.password || '',
    updatedAt: raw.updatedAt || new Date().toISOString(),
    isSystem: raw.isSystem ?? raw.id === 'default',
  };
};

export const loadUsers = async (): Promise<PlatformUser[]> => {
  const resp = await fetch(apiUrl('/api/users'));
  const data = await readJson(resp);
  if (!resp.ok) throw new Error(messageFromBody(data, `Request failed (${resp.status})`));
  const users = Array.isArray(data?.users) ? data.users : [];
  return users.map((user: Partial<PlatformUser> & { username: string }) => normalizeUser(user));
};

export async function apiCreateUser(values: {
  username: string;
  password: string;
  role: UserRoleType;
  roleName: string;
}): Promise<{ user: PlatformUser; message: string }> {
  const resp = await fetch(apiUrl('/api/users'), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(values),
  });
  const data = await readJson(resp);
  if (!resp.ok) throw new Error(messageFromBody(data, `Request failed (${resp.status})`));
  return {
    user: normalizeUser(data.user),
    message: data.message || `User '${values.username}' created successfully`,
  };
}

export async function apiUpdateUser(
  userId: string,
  values: { username: string; role: UserRoleType; roleName: string },
): Promise<{ user: PlatformUser; message: string }> {
  const resp = await fetch(apiUrl(`/api/users/${encodeURIComponent(userId)}`), {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(values),
  });
  const data = await readJson(resp);
  if (!resp.ok) throw new Error(messageFromBody(data, `Request failed (${resp.status})`));
  return {
    user: normalizeUser(data.user),
    message: data.message || 'User updated successfully',
  };
}

export async function apiChangePassword(
  userId: string,
  password: string,
): Promise<{ user: PlatformUser; message: string }> {
  const resp = await fetch(apiUrl(`/api/users/${encodeURIComponent(userId)}/password`), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ password }),
  });
  const data = await readJson(resp);
  if (!resp.ok) throw new Error(messageFromBody(data, `Request failed (${resp.status})`));
  return {
    user: normalizeUser(data.user),
    message: data.message || 'Password updated successfully',
  };
}

export async function apiDeleteUser(userId: string): Promise<{ message: string }> {
  const resp = await fetch(apiUrl(`/api/users/${encodeURIComponent(userId)}`), {
    method: 'DELETE',
  });
  const data = await readJson(resp);
  if (!resp.ok) throw new Error(messageFromBody(data, `Request failed (${resp.status})`));
  return { message: data?.message || 'User deleted successfully' };
}

/** @deprecated localStorage persistence removed — use API helpers. */
export const saveUsers = (_users: PlatformUser[]) => {
  // no-op: users are persisted in Postgres via /api/users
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
    password: '',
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
