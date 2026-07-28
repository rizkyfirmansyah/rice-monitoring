import * as React from 'react';
import { Plus, Shield } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { SearchInput } from '@/components/ui/search-input';
import { Skeleton } from '@/components/ui/skeleton';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { AppToast } from '@/components/ui/app-toast';
import { UserTable } from '@/features/role-management/UserTable';
import { MobileUserCard } from '@/features/role-management/MobileUserCard';
import { UserDialog } from '@/features/role-management/UserDialog';
import { ChangePasswordDialog } from '@/features/role-management/ChangePasswordDialog';
import { DeleteUserDialog } from '@/features/role-management/DeleteUserDialog';
import {
  apiChangePassword,
  apiCreateUser,
  apiDeleteUser,
  apiUpdateUser,
  duplicateUser,
  loadUsers,
} from '@/utils/roles';
import { getLoggedInUser, patchLoggedInUser } from '@/utils/auth';
import type {
  ChangePasswordFormValues,
  EditUserFormValues,
  PlatformUser,
  UserFilter,
  UserFormValues,
} from '@/types/roles';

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
      <h3 className="text-lg font-semibold text-foreground">No Users Found</h3>
      <p className="mt-2 max-w-sm text-sm text-muted-foreground">
        Create a user account to manage platform access.
      </p>
      <Button className="mt-6" onClick={onCreate}>
        <Plus className="h-4 w-4" />
        Add User
      </Button>
    </div>
  );
}

export default function RoleManagementPage() {
  const [users, setUsers] = React.useState<PlatformUser[]>([]);
  const [loading, setLoading] = React.useState(true);
  const [search, setSearch] = React.useState('');
  const [filter, setFilter] = React.useState<UserFilter>('all');
  const [page, setPage] = React.useState(1);

  const [dialogOpen, setDialogOpen] = React.useState(false);
  const [dialogMode, setDialogMode] = React.useState<'create' | 'edit'>('create');
  const [selectedUser, setSelectedUser] = React.useState<PlatformUser | null>(null);

  const [passwordDialogOpen, setPasswordDialogOpen] = React.useState(false);
  const [passwordUser, setPasswordUser] = React.useState<PlatformUser | null>(null);
  const [passwordBusy, setPasswordBusy] = React.useState(false);

  const [deleteOpen, setDeleteOpen] = React.useState(false);
  const [userToDelete, setUserToDelete] = React.useState<PlatformUser | null>(null);

  const [toast, setToast] = React.useState<{ open: boolean; type: string; text: string }>({
    open: false,
    type: 'info',
    text: '',
  });

  const showToast = React.useCallback((type: string, text: string) => {
    setToast({ open: true, type, text });
  }, []);

  const refreshUsers = React.useCallback(async () => {
    const next = await loadUsers();
    setUsers(next);
    return next;
  }, []);

  React.useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const next = await loadUsers();
        if (!cancelled) setUsers(next);
      } catch (e) {
        if (!cancelled) {
          showToast('error', e instanceof Error ? e.message : 'Failed to load users');
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [showToast]);

  const filteredUsers = React.useMemo(() => {
    const query = search.trim().toLowerCase();

    return users.filter((user) => {
      const matchesFilter = filter === 'all' || user.role === filter;
      const matchesSearch =
        !query ||
        user.username.toLowerCase().includes(query) ||
        user.roleName.toLowerCase().includes(query);

      return matchesFilter && matchesSearch;
    });
  }, [users, search, filter]);

  const totalPages = Math.max(1, Math.ceil(filteredUsers.length / PAGE_SIZE));

  React.useEffect(() => {
    if (page > totalPages) {
      setPage(totalPages);
    }
  }, [page, totalPages]);

  const paginatedUsers = React.useMemo(() => {
    const start = (page - 1) * PAGE_SIZE;
    return filteredUsers.slice(start, start + PAGE_SIZE);
  }, [filteredUsers, page]);

  const existingUsernames = users.map((user) => user.username);

  const openCreateDialog = () => {
    setDialogMode('create');
    setSelectedUser(null);
    setDialogOpen(true);
  };

  const openEditDialog = (user: PlatformUser) => {
    setDialogMode('edit');
    setSelectedUser(user);
    setDialogOpen(true);
  };

  const openPasswordDialog = (user: PlatformUser) => {
    setPasswordUser(user);
    setPasswordDialogOpen(true);
  };

  const openDeleteDialog = (user: PlatformUser) => {
    setUserToDelete(user);
    setDeleteOpen(true);
  };

  const handleSaveUser = async (values: UserFormValues | EditUserFormValues) => {
    try {
      if (dialogMode === 'create') {
        const createValues = values as UserFormValues;
        const result = await apiCreateUser({
          username: createValues.username,
          roleName: createValues.roleName,
          role: createValues.role,
          password: createValues.password,
        });
        await refreshUsers();
        showToast('success', result.message);
      } else if (selectedUser) {
        const result = await apiUpdateUser(selectedUser.id, {
          username: values.username,
          roleName: values.roleName,
          role: values.role,
        });
        const loggedIn = getLoggedInUser();
        if (loggedIn?.username === selectedUser.username) {
          patchLoggedInUser({
            username: result.user.username,
            role: result.user.role,
            roleName: result.user.roleName,
          });
        }
        await refreshUsers();
        showToast('success', result.message);
      }

      setDialogOpen(false);
      setSelectedUser(null);
    } catch (e) {
      showToast('error', e instanceof Error ? e.message : 'Failed to save user');
      throw e;
    }
  };

  const handleDuplicateUser = async (user: PlatformUser) => {
    try {
      const draft = duplicateUser(user, existingUsernames);
      const tempPassword = `tmp-${Math.random().toString(36).slice(2, 10)}`;
      const result = await apiCreateUser({
        username: draft.username,
        roleName: draft.roleName,
        role: draft.role,
        password: tempPassword,
      });
      await refreshUsers();
      showToast('success', `${result.message}. Temporary password: ${tempPassword}`);
    } catch (e) {
      showToast('error', e instanceof Error ? e.message : 'Failed to duplicate user');
    }
  };

  const handleChangePassword = async (values: ChangePasswordFormValues) => {
    if (!passwordUser) return;

    setPasswordBusy(true);
    try {
      const result = await apiChangePassword(passwordUser.id, values.password);
      await refreshUsers();
      showToast('success', result.message);
      setPasswordDialogOpen(false);
      setPasswordUser(null);
    } catch (e) {
      const message = e instanceof Error ? e.message : 'Failed to update password';
      showToast('error', message);
      throw e;
    } finally {
      setPasswordBusy(false);
    }
  };

  const handleDeleteUser = async () => {
    if (!userToDelete) return;

    try {
      const result = await apiDeleteUser(userToDelete.id);
      await refreshUsers();
      showToast('success', result.message);
      setDeleteOpen(false);
      setUserToDelete(null);
    } catch (e) {
      showToast('error', e instanceof Error ? e.message : 'Failed to delete user');
    }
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
            <p className="text-sm text-[#64748B]">Manage user accounts and system role assignments.</p>
          </div>
          <Button onClick={openCreateDialog} className="w-full sm:w-auto">
            <Plus className="h-4 w-4" />
            Add User
          </Button>
        </header>

        {users.length === 0 ? (
          <EmptyState onCreate={openCreateDialog} />
        ) : (
          <>
            <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
              <SearchInput
                value={search}
                onChange={(event) => {
                  setSearch(event.target.value);
                  setPage(1);
                }}
                placeholder="Search users..."
                aria-label="Search users"
                containerClassName="w-full md:max-w-sm"
              />

              <Select
                value={filter}
                onValueChange={(value: UserFilter) => {
                  setFilter(value);
                  setPage(1);
                }}
              >
                <SelectTrigger className="w-full md:w-44" aria-label="Filter by role">
                  <SelectValue placeholder="All Roles" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">All Roles</SelectItem>
                  <SelectItem value="administrator">Administrator</SelectItem>
                  <SelectItem value="analyst">Analyst</SelectItem>
                </SelectContent>
              </Select>
            </div>

            <UserTable
              users={paginatedUsers}
              onEdit={openEditDialog}
              onDuplicate={handleDuplicateUser}
              onChangePassword={openPasswordDialog}
              onDelete={openDeleteDialog}
            />

            <div className="space-y-3 md:hidden">
              {paginatedUsers.length === 0 ? (
                <div className="rounded-xl border border-border bg-card px-4 py-10 text-center text-sm text-muted-foreground shadow-sm">
                  No users match your search.
                </div>
              ) : (
                paginatedUsers.map((user) => (
                  <MobileUserCard
                    key={user.id}
                    user={user}
                    onEdit={openEditDialog}
                    onDuplicate={handleDuplicateUser}
                    onChangePassword={openPasswordDialog}
                    onDelete={openDeleteDialog}
                  />
                ))
              )}
            </div>

            {filteredUsers.length > PAGE_SIZE ? (
              <div className="flex flex-col items-center justify-between gap-3 sm:flex-row">
                <p className="text-sm text-muted-foreground">
                  Showing {(page - 1) * PAGE_SIZE + 1}–{Math.min(page * PAGE_SIZE, filteredUsers.length)} of {filteredUsers.length}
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

        <UserDialog
          open={dialogOpen}
          mode={dialogMode}
          user={selectedUser}
          existingUsernames={existingUsernames}
          onOpenChange={setDialogOpen}
          onSubmit={handleSaveUser}
        />

        <ChangePasswordDialog
          open={passwordDialogOpen}
          username={passwordUser?.username || ''}
          busy={passwordBusy}
          onOpenChange={setPasswordDialogOpen}
          onSubmit={handleChangePassword}
        />

        <DeleteUserDialog
          open={deleteOpen}
          user={userToDelete}
          onOpenChange={setDeleteOpen}
          onConfirm={handleDeleteUser}
        />

        <AppToast
          open={toast.open && !!toast.text}
          type={toast.type}
          message={toast.text}
          delayMs={toast.type === 'error' ? 9000 : 4000}
          autohide={toast.type !== 'error'}
          onClose={() => setToast((current) => ({ ...current, open: false }))}
        />
      </div>
    </div>
  );
}
