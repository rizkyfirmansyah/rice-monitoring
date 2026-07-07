export type UserRoleType = 'administrator' | 'analyst';

export type PlatformUser = {
  id: string;
  username: string;
  roleName: string;
  role: UserRoleType;
  password: string;
  updatedAt: string;
  isSystem?: boolean;
};

export type UserFormValues = {
  username: string;
  roleName: string;
  role: UserRoleType;
  password: string;
  passwordConfirmation: string;
};

export type EditUserFormValues = {
  username: string;
  roleName: string;
  role: UserRoleType;
};

export type ChangePasswordFormValues = {
  password: string;
  passwordConfirmation: string;
};

export type UserFilter = 'all' | 'administrator' | 'analyst';

export const ROLE_OPTIONS = {
  administrator: {
    label: 'Administrator',
    defaultRoleName: 'Administrator',
    description: 'Full system access to all platform features and configuration.',
  },
  analyst: {
    label: 'Analyst',
    defaultRoleName: 'Analyst',
    description:
      'Access to Training Samples, sequential pipeline steps, and all configured variables in the scheduled pipeline.',
  },
} as const satisfies Record<UserRoleType, { label: string; defaultRoleName: string; description: string }>;
