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
import type { PlatformUser } from '@/types/roles';

type DeleteUserDialogProps = {
  open: boolean;
  user: PlatformUser | null;
  onOpenChange: (open: boolean) => void;
  onConfirm: () => void;
};

export function DeleteUserDialog({ open, user, onOpenChange, onConfirm }: DeleteUserDialogProps) {
  const [confirmUsername, setConfirmUsername] = React.useState('');

  React.useEffect(() => {
    if (!open) {
      setConfirmUsername('');
    }
  }, [open]);

  const canDelete = user ? confirmUsername === user.username : false;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Delete User?</DialogTitle>
          <DialogDescription>
            This action cannot be undone. Type <strong>{user?.username}</strong> below to confirm deletion.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-2">
          <Label htmlFor="delete-confirm-username">Username</Label>
          <Input
            id="delete-confirm-username"
            value={confirmUsername}
            onChange={(event) => setConfirmUsername(event.target.value)}
            placeholder="Enter username to confirm"
            autoComplete="off"
          />
        </div>

        <DialogFooter className="gap-2 sm:gap-0">
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button variant="destructive" onClick={onConfirm} disabled={!canDelete}>
            Delete
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
