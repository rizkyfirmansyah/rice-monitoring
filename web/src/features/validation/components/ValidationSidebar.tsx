import { cn } from '@/lib/utils';

export type ValidationTabId = 'sample-aoi' | 'profiles' | 'accuracy';

const ITEMS: Array<{ id: ValidationTabId; label: string }> = [
  { id: 'sample-aoi', label: 'Sample & AOI' },
  { id: 'profiles', label: 'Profiles' },
  { id: 'accuracy', label: 'Accuracy' },
];

type ValidationSidebarProps = {
  activeTab: ValidationTabId;
  onChangeTab: (tab: ValidationTabId) => void;
};

export default function ValidationSidebar({ activeTab, onChangeTab }: ValidationSidebarProps) {
  return (
    <aside className="w-full rounded-xl border border-slate-200 bg-white p-3 shadow-sm md:w-56 md:min-w-56">
      <p className="px-2 pb-2 text-sm font-semibold text-slate-900">Validation</p>
      <div className="space-y-1">
        {ITEMS.map((item) => {
          const active = item.id === activeTab;
          return (
            <button
              key={item.id}
              type="button"
              className={cn(
                'flex w-full items-center gap-2 rounded-lg px-2 py-2 text-left text-sm transition-colors',
                active
                  ? 'bg-slate-100 font-semibold text-slate-900'
                  : 'text-slate-600 hover:bg-slate-50 hover:text-slate-800',
              )}
              onClick={() => onChangeTab(item.id)}
            >
              <span className={cn('h-1.5 w-1.5 rounded-full', active ? 'bg-slate-800' : 'bg-slate-300')} />
              {item.label}
            </button>
          );
        })}
      </div>
    </aside>
  );
}
