import * as React from 'react';
import { Eye, EyeOff } from 'lucide-react';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { ROLE_OPTIONS, type EditUserFormValues, type PlatformUser, type UserFormValues, type UserRoleType } from '@/types/roles';

type UserDialogProps = {
  open: boolean;
  mode: 'create' | 'edit';
  user: PlatformUser | null;
  existingUsernames: string[];
  onOpenChange: (open: boolean) => void;
  onSubmit: (values: UserFormValues | EditUserFormValues) => void | Promise<void>;
};

const emptyCreateForm: UserFormValues = {
  username: '',
  roleName: ROLE_OPTIONS.administrator.defaultRoleName,
  role: 'administrator',
  password: '',
  passwordConfirmation: '',
};

const emptyEditForm: EditUserFormValues = {
  username: '',
  roleName: ROLE_OPTIONS.administrator.defaultRoleName,
  role: 'administrator',
};

export function UserDialog({
  open,
  mode,
  user,
  existingUsernames,
  onOpenChange,
  onSubmit,
}: UserDialogProps) {
  const [form, setForm] = React.useState<UserFormValues | EditUserFormValues>(emptyCreateForm);
  const [error, setError] = React.useState('');
  const [submitting, setSubmitting] = React.useState(false);
  const [showPassword, setShowPassword] = React.useState(false);
  const [showConfirm, setShowConfirm] = React.useState(false);

  React.useEffect(() => {
    if (!open) return;

    if (mode === 'edit' && user) {
      setForm({
        username: user.username,
        roleName: user.roleName,
        role: user.role,
      });
    } else {
      setForm(emptyCreateForm);
    }
    setError('');
    setSubmitting(false);
    setShowPassword(false);
    setShowConfirm(false);
  }, [open, mode, user]);

  const handleRoleChange = (role: UserRoleType) => {
    setForm((current) => ({
      ...current,
      role,
      roleName: ROLE_OPTIONS[role].defaultRoleName,
    }));
  };

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    setError('');

    const username = form.username.trim();
    const roleName = form.roleName.trim();

    if (!username || !roleName) {
      setError('Username and role name are required.');
      return;
    }

    const usernameTaken = existingUsernames.some(
      (existing) => existing.toLowerCase() === username.toLowerCase() && existing !== user?.username,
    );

    if (usernameTaken) {
      setError('This username is already in use.');
      return;
    }

    if (mode === 'create') {
      const createForm = form as UserFormValues;
      if (!createForm.password.trim()) {
        setError('Password is required.');
        return;
      }
      if (createForm.password !== createForm.passwordConfirmation) {
        setError('Passwords do not match.');
        return;
      }
      setSubmitting(true);
      try {
        await onSubmit({
          username,
          roleName,
          role: form.role,
          password: createForm.password,
          passwordConfirmation: createForm.passwordConfirmation,
        });
      } catch (e) {
        setError(e instanceof Error ? e.message : 'Failed to save user.');
      } finally {
        setSubmitting(false);
      }
      return;
    }

    setSubmitting(true);
    try {
      await onSubmit({ username, roleName, role: form.role });
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to save user.');
    } finally {
      setSubmitting(false);
    }
  };

  const selectedRole = ROLE_OPTIONS[form.role];

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{mode === 'create' ? 'Add User' : 'Edit User'}</DialogTitle>
          <DialogDescription>
            {mode === 'create'
              ? 'Create a new user account and assign a system role.'
              : 'Update user details and role assignment.'}
          </DialogDescription>
        </DialogHeader>

        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="space-y-2">
            <Label htmlFor="user-username">Username</Label>
            <Input
              id="user-username"
              value={form.username}
              onChange={(event) => setForm((current) => ({ ...current, username: event.target.value }))}
              placeholder="Enter username"
              autoComplete="off"
              required
            />
          </div>

          <div className="space-y-2">
            <Label htmlFor="user-role-name">Role Name</Label>
            <Input
              id="user-role-name"
              value={form.roleName}
              onChange={(event) => setForm((current) => ({ ...current, roleName: event.target.value }))}
              placeholder="e.g. Administrator"
              required
            />
          </div>

          <div className="space-y-2">
            <Label htmlFor="user-role">Role</Label>
            <Select value={form.role} onValueChange={(value: UserRoleType) => handleRoleChange(value)}>
              <SelectTrigger id="user-role">
                <SelectValue placeholder="Select role" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="administrator">Administrator</SelectItem>
                <SelectItem value="analyst">Analyst</SelectItem>
              </SelectContent>
            </Select>
            <p className="text-xs text-muted-foreground">{selectedRole.description}</p>
          </div>

          {mode === 'create' ? (
            <>
              <div className="space-y-2">
                <Label htmlFor="user-password">Password</Label>
                <div className="relative">
                  <Input
                    id="user-password"
                    type={showPassword ? 'text' : 'password'}
                    value={(form as UserFormValues).password}
                    onChange={(event) =>
                      setForm((current) => ({ ...current, password: event.target.value } as UserFormValues))
                    }
                    autoComplete="new-password"
                    className="pr-10"
                    required
                    disabled={submitting}
                  />
                  <button
                    type="button"
                    className="absolute right-2 top-1/2 inline-flex h-7 w-7 -translate-y-1/2 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                    onClick={() => setShowPassword((prev) => !prev)}
                    aria-label={showPassword ? 'Hide password' : 'Show password'}
                    aria-pressed={showPassword}
                    disabled={submitting}
                  >
                    {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                  </button>
                </div>
              </div>

              <div className="space-y-2">
                <Label htmlFor="user-password-confirmation">Password Confirmation</Label>
                <div className="relative">
                  <Input
                    id="user-password-confirmation"
                    type={showConfirm ? 'text' : 'password'}
                    value={(form as UserFormValues).passwordConfirmation}
                    onChange={(event) =>
                      setForm((current) => ({
                        ...current,
                        passwordConfirmation: event.target.value,
                      } as UserFormValues))
                    }
                    autoComplete="new-password"
                    className="pr-10"
                    required
                    disabled={submitting}
                  />
                  <button
                    type="button"
                    className="absolute right-2 top-1/2 inline-flex h-7 w-7 -translate-y-1/2 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                    onClick={() => setShowConfirm((prev) => !prev)}
                    aria-label={showConfirm ? 'Hide password confirmation' : 'Show password confirmation'}
                    aria-pressed={showConfirm}
                    disabled={submitting}
                  >
                    {showConfirm ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                  </button>
                </div>
              </div>
            </>
          ) : null}

          {error ? <p className="text-sm text-destructive">{error}</p> : null}

          <DialogFooter className="gap-2 sm:gap-0">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={submitting}>
              Cancel
            </Button>
            <Button type="submit" disabled={submitting}>
              {submitting ? 'Saving…' : mode === 'create' ? 'Create User' : 'Save Changes'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
