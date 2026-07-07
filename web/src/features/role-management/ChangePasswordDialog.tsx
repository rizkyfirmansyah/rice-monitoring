import * as React from 'react';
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
import type { ChangePasswordFormValues } from '@/types/roles';

type ChangePasswordDialogProps = {
  open: boolean;
  username: string;
  onOpenChange: (open: boolean) => void;
  onSubmit: (values: ChangePasswordFormValues) => void;
};

const emptyForm: ChangePasswordFormValues = {
  password: '',
  passwordConfirmation: '',
};

export function ChangePasswordDialog({
  open,
  username,
  onOpenChange,
  onSubmit,
}: ChangePasswordDialogProps) {
  const [form, setForm] = React.useState<ChangePasswordFormValues>(emptyForm);
  const [error, setError] = React.useState('');

  React.useEffect(() => {
    if (!open) {
      setForm(emptyForm);
      setError('');
    }
  }, [open]);

  const handleSubmit = (event: React.FormEvent) => {
    event.preventDefault();
    setError('');

    if (!form.password.trim()) {
      setError('Password is required.');
      return;
    }

    if (form.password !== form.passwordConfirmation) {
      setError('Passwords do not match.');
      return;
    }

    onSubmit({
      password: form.password,
      passwordConfirmation: form.passwordConfirmation,
    });
    setForm(emptyForm);
    setError('');
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Change Password</DialogTitle>
          <DialogDescription>
            Set a new password for <strong>{username}</strong>.
          </DialogDescription>
        </DialogHeader>

        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="space-y-2">
            <Label htmlFor="new-password">Password</Label>
            <Input
              id="new-password"
              type="password"
              value={form.password}
              onChange={(event) => setForm((current) => ({ ...current, password: event.target.value }))}
              autoComplete="new-password"
              required
            />
          </div>

          <div className="space-y-2">
            <Label htmlFor="confirm-password">Password Confirmation</Label>
            <Input
              id="confirm-password"
              type="password"
              value={form.passwordConfirmation}
              onChange={(event) => setForm((current) => ({ ...current, passwordConfirmation: event.target.value }))}
              autoComplete="new-password"
              required
            />
          </div>

          {error ? <p className="text-sm text-destructive">{error}</p> : null}

          <DialogFooter className="gap-2 sm:gap-0">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit">Update Password</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
