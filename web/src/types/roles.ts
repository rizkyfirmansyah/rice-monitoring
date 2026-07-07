export type AdminUser = {
  id: string;
  username: string;
  password: string;
};

export type Role = {
  id: string;
  name: string;
  description: string;
  isSystem: boolean;
  assignedUserIds: string[];
  updatedAt: string;
};

export type RoleFormValues = {
  name: string;
  description: string;
  assignedUserIds: string[];
};

export type RoleFilter = 'all' | 'administrator' | 'analyst';
