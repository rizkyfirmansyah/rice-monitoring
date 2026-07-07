import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { formatUpdatedAt, formatUserCount } from '@/utils/roles';
import type { Role } from '@/types/roles';
import { Copy, MoreVertical, Pencil, Trash2, Users } from 'lucide-react';

type MobileRoleCardProps = {
  role: Role;
  onEdit: (role: Role) => void;
  onAssignUsers: (role: Role) => void;
  onDuplicate: (role: Role) => void;
  onDelete: (role: Role) => void;
};

export function MobileRoleCard({
  role,
  onEdit,
  onAssignUsers,
  onDuplicate,
  onDelete,
}: MobileRoleCardProps) {
  return (
    <Card className="overflow-hidden">
      <CardContent className="space-y-4 p-4">
        <div className="flex items-start justify-between gap-3">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="text-base font-semibold text-foreground">{role.name}</h3>
              {role.isSystem ? <Badge variant="subtle">System</Badge> : null}
            </div>
            <p className="text-sm text-muted-foreground">{role.description}</p>
          </div>

          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="outline" size="icon" className="h-9 w-9 shrink-0" aria-label={`Actions for ${role.name}`}>
                <MoreVertical className="h-4 w-4" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onClick={() => onEdit(role)}>
                <Pencil className="h-4 w-4" />
                Edit Role
              </DropdownMenuItem>
              <DropdownMenuItem onClick={() => onAssignUsers(role)}>
                <Users className="h-4 w-4" />
                Assign Users
              </DropdownMenuItem>
              <DropdownMenuItem onClick={() => onDuplicate(role)}>
                <Copy className="h-4 w-4" />
                Duplicate Role
              </DropdownMenuItem>
              {!role.isSystem ? (
                <>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem
                    className="text-destructive focus:text-destructive"
                    onClick={() => onDelete(role)}
                  >
                    <Trash2 className="h-4 w-4" />
                    Delete Role
                  </DropdownMenuItem>
                </>
              ) : null}
            </DropdownMenuContent>
          </DropdownMenu>
        </div>

        <div className="grid grid-cols-2 gap-3 text-sm">
          <div>
            <p className="text-muted-foreground">Assigned Users</p>
            <p className="font-medium text-foreground">{formatUserCount(role.assignedUserIds.length)}</p>
          </div>
          <div>
            <p className="text-muted-foreground">Updated</p>
            <p className="font-medium text-foreground">{formatUpdatedAt(role.updatedAt)}</p>
          </div>
        </div>

        <Button variant="outline" className="h-11 w-full" onClick={() => onEdit(role)}>
          <Pencil className="h-4 w-4" />
          Edit
        </Button>
      </CardContent>
    </Card>
  );
}
