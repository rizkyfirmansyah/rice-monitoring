import {
  flexRender,
  getCoreRowModel,
  useReactTable,
  type ColumnDef,
} from '@tanstack/react-table';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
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

type UserTableProps = {
  users: PlatformUser[];
  onEdit: (user: PlatformUser) => void;
  onDuplicate: (user: PlatformUser) => void;
  onChangePassword: (user: PlatformUser) => void;
  onDelete: (user: PlatformUser) => void;
};

export function UserTable({
  users,
  onEdit,
  onDuplicate,
  onChangePassword,
  onDelete,
}: UserTableProps) {
  const columns: ColumnDef<PlatformUser>[] = [
    {
      accessorKey: 'username',
      header: 'Username',
      cell: ({ row }) => (
        <div className="flex items-center gap-2">
          <span className="font-medium text-foreground">{row.original.username}</span>
          {row.original.isSystem ? <Badge variant="subtle">System</Badge> : null}
        </div>
      ),
    },
    {
      accessorKey: 'roleName',
      header: 'Role Name',
      cell: ({ row }) => (
        <span className="text-foreground">{row.original.roleName}</span>
      ),
    },
    {
      accessorKey: 'role',
      header: 'Role',
      cell: ({ row }) => (
        <Badge variant={row.original.role === 'administrator' ? 'default' : 'secondary'}>
          {getRoleLabel(row.original.role)}
        </Badge>
      ),
    },
    {
      id: 'updatedAt',
      header: 'Updated At',
      cell: ({ row }) => (
        <span className="text-muted-foreground">{formatUpdatedAt(row.original.updatedAt)}</span>
      ),
    },
    {
      id: 'actions',
      header: () => <span className="sr-only">Actions</span>,
      cell: ({ row }) => (
        <div className="flex justify-end">
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button
                variant="ghost"
                size="icon"
                className="h-8 w-8"
                aria-label={`Actions for ${row.original.username}`}
              >
                <MoreVertical className="h-4 w-4" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onClick={() => onEdit(row.original)}>
                <Pencil className="h-4 w-4" />
                Edit User
              </DropdownMenuItem>
              <DropdownMenuItem onClick={() => onDuplicate(row.original)}>
                <Copy className="h-4 w-4" />
                Duplicate User
              </DropdownMenuItem>
              <DropdownMenuItem onClick={() => onChangePassword(row.original)}>
                <KeyRound className="h-4 w-4" />
                Change Password
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem
                className="text-destructive focus:text-destructive"
                onClick={() => onDelete(row.original)}
              >
                <Trash2 className="h-4 w-4" />
                Delete User
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      ),
    },
  ];

  const table = useReactTable({
    data: users,
    columns,
    getCoreRowModel: getCoreRowModel(),
  });

  return (
    <div className="hidden overflow-hidden rounded-xl border border-border bg-card shadow-sm md:block">
      <table className="w-full caption-bottom text-sm">
        <thead className="border-b border-border bg-muted/40">
          {table.getHeaderGroups().map((headerGroup) => (
            <tr key={headerGroup.id}>
              {headerGroup.headers.map((header) => (
                <th
                  key={header.id}
                  className="h-11 px-4 text-left align-middle text-xs font-semibold uppercase tracking-wide text-muted-foreground last:text-right"
                >
                  {header.isPlaceholder
                    ? null
                    : flexRender(header.column.columnDef.header, header.getContext())}
                </th>
              ))}
            </tr>
          ))}
        </thead>
        <tbody>
          {table.getRowModel().rows.length === 0 ? (
            <tr>
              <td colSpan={columns.length} className="h-24 text-center text-muted-foreground">
                No users match your search.
              </td>
            </tr>
          ) : (
            table.getRowModel().rows.map((row) => (
              <tr
                key={row.id}
                className="border-b border-border transition-colors last:border-0 hover:bg-muted/30"
              >
                {row.getVisibleCells().map((cell) => (
                  <td key={cell.id} className="px-4 py-4 align-middle last:text-right">
                    {flexRender(cell.column.columnDef.cell, cell.getContext())}
                  </td>
                ))}
              </tr>
            ))
          )}
        </tbody>
      </table>
    </div>
  );
}
