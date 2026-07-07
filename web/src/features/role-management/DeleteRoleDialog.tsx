import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import type { Role } from '@/types/roles';

type DeleteRoleDialogProps = {
  open: boolean;
  role: Role | null;
  onOpenChange: (open: boolean) => void;
  onConfirm: () => void;
};

export function DeleteRoleDialog({ open, role, onOpenChange, onConfirm }: DeleteRoleDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Delete Role?</DialogTitle>
          <DialogDescription>
            {role
              ? `This will permanently delete the "${role.name}" role. This action cannot be undone.`
              : 'This action cannot be undone.'}
          </DialogDescription>
        </DialogHeader>
        <DialogFooter className="gap-2 sm:gap-0">
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button variant="destructive" onClick={onConfirm}>
            Delete
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
