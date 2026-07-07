import * as React from 'react';
import { Plus, Search, Shield } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Skeleton } from '@/components/ui/skeleton';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { RoleTable } from '@/features/role-management/RoleTable';
import { MobileRoleCard } from '@/features/role-management/MobileRoleCard';
import { RoleDialog } from '@/features/role-management/RoleDialog';
import { DeleteRoleDialog } from '@/features/role-management/DeleteRoleDialog';
import {
  createRoleId,
  duplicateRole,
  loadRoles,
  loadUsers,
  saveRoles,
} from '@/utils/roles';
import type { AdminUser, Role, RoleFilter, RoleFormValues } from '@/types/roles';

const PAGE_SIZE = 10;

function RoleManagementSkeleton() {
  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-start">
        <div className="space-y-2">
          <Skeleton className="h-8 w-48" />
          <Skeleton className="h-4 w-72" />
        </div>
        <Skeleton className="h-10 w-28" />
      </div>

      <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
        <Skeleton className="h-10 w-full md:max-w-sm" />
        <Skeleton className="h-10 w-full md:w-44" />
      </div>

      <div className="hidden space-y-2 md:block">
        <Skeleton className="h-11 w-full rounded-xl" />
        <Skeleton className="h-16 w-full rounded-xl" />
        <Skeleton className="h-16 w-full rounded-xl" />
      </div>

      <div className="space-y-3 md:hidden">
        <Skeleton className="h-44 w-full rounded-xl" />
        <Skeleton className="h-44 w-full rounded-xl" />
      </div>
    </div>
  );
}

function EmptyState({ onCreate }: { onCreate: () => void }) {
  return (
    <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-border bg-card px-6 py-16 text-center shadow-sm">
      <div className="mb-4 flex h-12 w-12 items-center justify-center rounded-full bg-primary/10 text-primary">
        <Shield className="h-6 w-6" aria-hidden="true" />
      </div>
      <h3 className="text-lg font-semibold text-foreground">No Roles Found</h3>
      <p className="mt-2 max-w-sm text-sm text-muted-foreground">
        Create a role to manage access permissions.
      </p>
      <Button className="mt-6" onClick={onCreate}>
        <Plus className="h-4 w-4" />
        Create Role
      </Button>
    </div>
  );
}

export default function RoleManagementPage() {
  const [roles, setRoles] = React.useState<Role[]>([]);
  const [users, setUsers] = React.useState<AdminUser[]>([]);
  const [loading, setLoading] = React.useState(true);
  const [search, setSearch] = React.useState('');
  const [filter, setFilter] = React.useState<RoleFilter>('all');
  const [page, setPage] = React.useState(1);

  const [dialogOpen, setDialogOpen] = React.useState(false);
  const [dialogMode, setDialogMode] = React.useState<'create' | 'edit'>('create');
  const [focusAssignment, setFocusAssignment] = React.useState(false);
  const [selectedRole, setSelectedRole] = React.useState<Role | null>(null);

  const [deleteOpen, setDeleteOpen] = React.useState(false);
  const [roleToDelete, setRoleToDelete] = React.useState<Role | null>(null);

  React.useEffect(() => {
    const timer = window.setTimeout(() => {
      setRoles(loadRoles());
      setUsers(loadUsers());
      setLoading(false);
    }, 350);

    return () => window.clearTimeout(timer);
  }, []);

  const persistRoles = (nextRoles: Role[]) => {
    setRoles(nextRoles);
    saveRoles(nextRoles);
  };

  const filteredRoles = React.useMemo(() => {
    const query = search.trim().toLowerCase();

    return roles.filter((role) => {
      const matchesFilter =
        filter === 'all' ||
        role.name.toLowerCase() === filter;

      const matchesSearch =
        !query ||
        role.name.toLowerCase().includes(query) ||
        role.description.toLowerCase().includes(query);

      return matchesFilter && matchesSearch;
    });
  }, [roles, search, filter]);

  const totalPages = Math.max(1, Math.ceil(filteredRoles.length / PAGE_SIZE));

  React.useEffect(() => {
    if (page > totalPages) {
      setPage(totalPages);
    }
  }, [page, totalPages]);

  const paginatedRoles = React.useMemo(() => {
    const start = (page - 1) * PAGE_SIZE;
    return filteredRoles.slice(start, start + PAGE_SIZE);
  }, [filteredRoles, page]);

  const openCreateDialog = () => {
    setDialogMode('create');
    setSelectedRole(null);
    setFocusAssignment(false);
    setDialogOpen(true);
  };

  const openEditDialog = (role: Role, assignUsers = false) => {
    setDialogMode('edit');
    setSelectedRole(role);
    setFocusAssignment(assignUsers);
    setDialogOpen(true);
  };

  const openDeleteDialog = (role: Role) => {
    setRoleToDelete(role);
    setDeleteOpen(true);
  };

  const handleSaveRole = (values: RoleFormValues) => {
    if (dialogMode === 'create') {
      const newRole: Role = {
        id: createRoleId(),
        name: values.name,
        description: values.description,
        isSystem: false,
        assignedUserIds: values.assignedUserIds,
        updatedAt: new Date().toISOString(),
      };
      persistRoles([...roles, newRole]);
    } else if (selectedRole) {
      persistRoles(
        roles.map((role) =>
          role.id === selectedRole.id
            ? {
                ...role,
                name: role.isSystem ? role.name : values.name,
                description: values.description,
                assignedUserIds: values.assignedUserIds,
                updatedAt: new Date().toISOString(),
              }
            : role,
        ),
      );
    }

    setDialogOpen(false);
    setSelectedRole(null);
    setFocusAssignment(false);
  };

  const handleDuplicateRole = (role: Role) => {
    persistRoles([...roles, duplicateRole(role)]);
  };

  const handleDeleteRole = () => {
    if (!roleToDelete || roleToDelete.isSystem) return;
    persistRoles(roles.filter((role) => role.id !== roleToDelete.id));
    setDeleteOpen(false);
    setRoleToDelete(null);
  };

  if (loading) {
    return (
      <div className="min-h-[calc(100vh-60px)] bg-[#F8FAFC] py-6">
        <div className="mx-auto flex w-full max-w-[1200px] flex-col gap-6 px-4 sm:px-6">
          <RoleManagementSkeleton />
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-[calc(100vh-60px)] bg-[#F8FAFC] py-6">
      <div className="mx-auto flex w-full max-w-[1200px] flex-col gap-6 px-4 sm:px-6">
        <header className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
          <div className="space-y-1">
            <h1 className="text-2xl font-bold tracking-tight text-[#0F172A]">Role Management</h1>
            <p className="text-sm text-[#64748B]">Manage administrator access and system roles.</p>
          </div>
          <Button onClick={openCreateDialog} className="w-full sm:w-auto">
            <Plus className="h-4 w-4" />
            Add Role
          </Button>
        </header>

        {roles.length === 0 ? (
          <EmptyState onCreate={openCreateDialog} />
        ) : (
          <>
            <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
              <div className="relative w-full md:max-w-sm">
                <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                <Input
                  value={search}
                  onChange={(event) => {
                    setSearch(event.target.value);
                    setPage(1);
                  }}
                  placeholder="Search roles..."
                  className="pl-9"
                  aria-label="Search roles"
                />
              </div>

              <Select
                value={filter}
                onValueChange={(value: RoleFilter) => {
                  setFilter(value);
                  setPage(1);
                }}
              >
                <SelectTrigger className="w-full md:w-44" aria-label="Filter roles">
                  <SelectValue placeholder="All Roles" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">All Roles</SelectItem>
                  <SelectItem value="administrator">Administrator</SelectItem>
                  <SelectItem value="analyst">Analyst</SelectItem>
                </SelectContent>
              </Select>
            </div>

            <RoleTable
              roles={paginatedRoles}
              onEdit={(role) => openEditDialog(role)}
              onAssignUsers={(role) => openEditDialog(role, true)}
              onDuplicate={handleDuplicateRole}
              onDelete={openDeleteDialog}
            />

            <div className="space-y-3 md:hidden">
              {paginatedRoles.length === 0 ? (
                <div className="rounded-xl border border-border bg-card px-4 py-10 text-center text-sm text-muted-foreground shadow-sm">
                  No roles match your search.
                </div>
              ) : (
                paginatedRoles.map((role) => (
                  <MobileRoleCard
                    key={role.id}
                    role={role}
                    onEdit={(item) => openEditDialog(item)}
                    onAssignUsers={(item) => openEditDialog(item, true)}
                    onDuplicate={handleDuplicateRole}
                    onDelete={openDeleteDialog}
                  />
                ))
              )}
            </div>

            {filteredRoles.length > PAGE_SIZE ? (
              <div className="flex flex-col items-center justify-between gap-3 sm:flex-row">
                <p className="text-sm text-muted-foreground">
                  Showing {(page - 1) * PAGE_SIZE + 1}–{Math.min(page * PAGE_SIZE, filteredRoles.length)} of {filteredRoles.length}
                </p>
                <div className="flex items-center gap-2">
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => setPage((current) => Math.max(1, current - 1))}
                    disabled={page === 1}
                  >
                    Previous
                  </Button>
                  <span className="text-sm text-muted-foreground">
                    Page {page} of {totalPages}
                  </span>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => setPage((current) => Math.min(totalPages, current + 1))}
                    disabled={page === totalPages}
                  >
                    Next
                  </Button>
                </div>
              </div>
            ) : null}
          </>
        )}

        <RoleDialog
          open={dialogOpen}
          mode={dialogMode}
          role={selectedRole}
          users={users}
          onOpenChange={setDialogOpen}
          onSubmit={handleSaveRole}
          focusAssignment={focusAssignment}
        />

        <DeleteRoleDialog
          open={deleteOpen}
          role={roleToDelete}
          onOpenChange={setDeleteOpen}
          onConfirm={handleDeleteRole}
        />
      </div>
    </div>
  );
}
