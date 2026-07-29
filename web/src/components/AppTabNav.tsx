import React from 'react';
import { ChartLine, Cog, SlidersHorizontal } from 'lucide-react';
import { useRole } from '@/context/RoleContext';
import { cn } from '@/lib/utils';

const TABS = [
  { id: 'ops' as const, label: 'Operations Dashboard', icon: ChartLine },
  { id: 'models' as const, label: 'Datasets & Models', icon: SlidersHorizontal },
  { id: 'validation' as const, label: 'Validation', icon: SlidersHorizontal },
  { id: 'admin' as const, label: 'System & API Config (.env)', icon: Cog, adminOnly: true },
];

export default function AppTabNav() {
  const { activeTab, setActiveTab, isAdmin, roleName } = useRole();
  const hideValidation =
    typeof roleName === 'string' &&
    ['viewer', 'operator'].some((blocked) => roleName.toLowerCase().includes(blocked));

  return (
    <div className="flex gap-4 overflow-x-auto border-b border-slate-200 text-sm font-medium [-ms-overflow-style:none] [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
      {TABS.filter((tab) => (!tab.adminOnly || isAdmin) && !(hideValidation && tab.id === 'validation')).map((tab) => {
        const Icon = tab.icon;
        const active = activeTab === tab.id;
        return (
          <button
            key={tab.id}
            type="button"
            onClick={() => setActiveTab(tab.id)}
            className={cn(
              'inline-flex items-center gap-2 whitespace-nowrap border-b-2 pb-3 transition-colors',
              active
                ? tab.adminOnly
                  ? 'border-amber-500 text-amber-600'
                  : 'border-blue-600 text-blue-600'
                : tab.adminOnly
                  ? 'border-transparent text-amber-500/80 hover:text-amber-600'
                  : 'border-transparent text-slate-500 hover:text-slate-800',
            )}
          >
            <Icon className="h-4 w-4" />
            {tab.label}
          </button>
        );
      })}
    </div>
  );
}
