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
import { Textarea } from '@/components/ui/textarea';
import { Label } from '@/components/ui/label';
import { UserMultiSelect } from './UserMultiSelect';
import type { AdminUser, Role, RoleFormValues } from '@/types/roles';

type RoleDialogProps = {
  open: boolean;
  mode: 'create' | 'edit';
  role: Role | null;
  users: AdminUser[];
  onOpenChange: (open: boolean) => void;
  onSubmit: (values: RoleFormValues) => void;
  focusAssignment?: boolean;
};

const emptyForm: RoleFormValues = {
  name: '',
  description: '',
  assignedUserIds: [],
};

export function RoleDialog({
  open,
  mode,
  role,
  users,
  onOpenChange,
  onSubmit,
  focusAssignment = false,
}: RoleDialogProps) {
  const [form, setForm] = React.useState<RoleFormValues>(emptyForm);
  const assignmentRef = React.useRef<HTMLDivElement>(null);

  React.useEffect(() => {
    if (!open) return;

    if (mode === 'edit' && role) {
      setForm({
        name: role.name,
        description: role.description,
        assignedUserIds: role.assignedUserIds,
      });
    } else {
      setForm(emptyForm);
    }
  }, [open, mode, role]);

  React.useEffect(() => {
    if (open && focusAssignment) {
      window.setTimeout(() => {
        assignmentRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
      }, 100);
    }
  }, [open, focusAssignment]);

  const handleSubmit = (event: React.FormEvent) => {
    event.preventDefault();
    if (!form.name.trim()) return;
    onSubmit({
      name: form.name.trim(),
      description: form.description.trim(),
      assignedUserIds: form.assignedUserIds,
    });
  };

  const isSystemRole = mode === 'edit' && role?.isSystem;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{mode === 'create' ? 'Add Role' : 'Edit Role'}</DialogTitle>
          <DialogDescription>
            {mode === 'create'
              ? 'Create a new role and assign users to manage access.'
              : 'Update role details and user assignments.'}
          </DialogDescription>
        </DialogHeader>

        <form onSubmit={handleSubmit} className="space-y-5">
          <div className="space-y-2">
            <Label htmlFor="role-name">Role Name</Label>
            <Input
              id="role-name"
              value={form.name}
              onChange={(event) => setForm((current) => ({ ...current, name: event.target.value }))}
              placeholder="e.g. Field Coordinator"
              disabled={isSystemRole}
              required
            />
          </div>

          <div className="space-y-2">
            <Label htmlFor="role-description">Description</Label>
            <Textarea
              id="role-description"
              value={form.description}
              onChange={(event) => setForm((current) => ({ ...current, description: event.target.value }))}
              placeholder="Describe what this role can access"
              rows={3}
            />
          </div>

          <div ref={assignmentRef}>
            <UserMultiSelect
              users={users}
              selectedUserIds={form.assignedUserIds}
              onChange={(assignedUserIds) => setForm((current) => ({ ...current, assignedUserIds }))}
            />
          </div>

          <DialogFooter className="gap-2 sm:gap-0">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit">
              {mode === 'create' ? 'Create Role' : 'Save Changes'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
