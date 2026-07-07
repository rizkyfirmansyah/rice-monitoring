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
import { formatUpdatedAt, getRoleLabel } from '@/utils/roles';
import type { PlatformUser } from '@/types/roles';
import { Copy, KeyRound, MoreVertical, Pencil, Trash2 } from 'lucide-react';

type MobileUserCardProps = {
  user: PlatformUser;
  onEdit: (user: PlatformUser) => void;
  onDuplicate: (user: PlatformUser) => void;
  onChangePassword: (user: PlatformUser) => void;
  onDelete: (user: PlatformUser) => void;
};

export function MobileUserCard({
  user,
  onEdit,
  onDuplicate,
  onChangePassword,
  onDelete,
}: MobileUserCardProps) {
  return (
    <Card className="overflow-hidden">
      <CardContent className="space-y-4 p-4">
        <div className="flex items-start justify-between gap-3">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="text-base font-semibold text-foreground">{user.username}</h3>
              {user.isSystem ? <Badge variant="subtle">System</Badge> : null}
            </div>
            <p className="text-sm text-muted-foreground">{user.roleName}</p>
            <Badge variant={user.role === 'administrator' ? 'default' : 'secondary'}>
              {getRoleLabel(user.role)}
            </Badge>
          </div>

          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button
                variant="outline"
                size="icon"
                className="h-9 w-9 shrink-0"
                aria-label={`Actions for ${user.username}`}
              >
                <MoreVertical className="h-4 w-4" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onClick={() => onEdit(user)}>
                <Pencil className="h-4 w-4" />
                Edit User
              </DropdownMenuItem>
              <DropdownMenuItem onClick={() => onDuplicate(user)}>
                <Copy className="h-4 w-4" />
                Duplicate User
              </DropdownMenuItem>
              <DropdownMenuItem onClick={() => onChangePassword(user)}>
                <KeyRound className="h-4 w-4" />
                Change Password
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem
                className="text-destructive focus:text-destructive"
                onClick={() => onDelete(user)}
              >
                <Trash2 className="h-4 w-4" />
                Delete User
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>

        <div className="text-sm">
          <p className="text-muted-foreground">Updated</p>
          <p className="font-medium text-foreground">{formatUpdatedAt(user.updatedAt)}</p>
        </div>

        <Button variant="outline" className="h-11 w-full" onClick={() => onEdit(user)}>
          <Pencil className="h-4 w-4" />
          Edit
        </Button>
      </CardContent>
    </Card>
  );
}
