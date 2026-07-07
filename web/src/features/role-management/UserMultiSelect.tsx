import * as React from 'react';
import { Check } from 'lucide-react';
import { cn } from '@/lib/utils';
import { SearchInput } from '@/components/ui/search-input';
import { Label } from '@/components/ui/label';
import type { AdminUser } from '@/types/roles';

type UserMultiSelectProps = {
  users: AdminUser[];
  selectedUserIds: string[];
  onChange: (userIds: string[]) => void;
};

export function UserMultiSelect({ users, selectedUserIds, onChange }: UserMultiSelectProps) {
  const [search, setSearch] = React.useState('');

  const filteredUsers = users.filter((user) =>
    user.username.toLowerCase().includes(search.trim().toLowerCase()),
  );

  const toggleUser = (userId: string) => {
    if (selectedUserIds.includes(userId)) {
      onChange(selectedUserIds.filter((id) => id !== userId));
      return;
    }
    onChange([...selectedUserIds, userId]);
  };

  return (
    <div className="space-y-3">
      <Label>Assigned Users</Label>
      <SearchInput
        placeholder="Search user"
        value={search}
        onChange={(event) => setSearch(event.target.value)}
        aria-label="Search users"
      />
      <div className="max-h-48 space-y-1 overflow-y-auto rounded-md border border-border p-2">
        {filteredUsers.length === 0 ? (
          <p className="px-2 py-3 text-sm text-muted-foreground">No users found.</p>
        ) : (
          filteredUsers.map((user) => {
            const isSelected = selectedUserIds.includes(user.id);
            return (
              <button
                key={user.id}
                type="button"
                onClick={() => toggleUser(user.id)}
                className={cn(
                  'flex w-full items-center gap-3 rounded-md px-3 py-2.5 text-left text-sm transition-colors hover:bg-accent',
                  isSelected && 'bg-accent/60',
                )}
              >
                <span
                  className={cn(
                    'flex h-4 w-4 shrink-0 items-center justify-center rounded border border-primary',
                    isSelected ? 'bg-primary text-primary-foreground' : 'bg-background',
                  )}
                  aria-hidden="true"
                >
                  {isSelected ? <Check className="h-3 w-3" /> : null}
                </span>
                <span className="font-medium text-foreground">{user.username}</span>
              </button>
            );
          })
        )}
      </div>
    </div>
  );
}
