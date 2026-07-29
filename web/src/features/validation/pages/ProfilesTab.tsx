import { useMemo, useState } from 'react';
import { Input } from '@/components/ui/input';
import { cn } from '@/lib/utils';
import ProfileCard from '@/features/validation/components/ProfileCard';
import ProfileModal from '@/features/validation/components/ProfileModal';
import type { PhenologyClass, ValidationPoint } from '@/features/validation/types/validation.types';

type ProfilesTabProps = {
  points: ValidationPoint[];
  selectedPointId?: string | null;
  onSelectPoint: (pointId: string) => void;
};

const FILTERS: Array<{ id: 'all' | PhenologyClass; label: string }> = [
  { id: 'all', label: 'All' },
  { id: 'flooded', label: 'Flooded' },
  { id: 'vegetative', label: 'Vegetative' },
  { id: 'generative', label: 'Generative' },
  { id: 'harvest', label: 'Harvest' },
  { id: 'fallow', label: 'Fallow' },
];

export default function ProfilesTab({ points, selectedPointId, onSelectPoint }: ProfilesTabProps) {
  const [classFilter, setClassFilter] = useState<'all' | PhenologyClass>('all');
  const [search, setSearch] = useState('');
  const [openPoint, setOpenPoint] = useState<ValidationPoint | null>(null);

  const filtered = useMemo(() => {
    const keyword = search.trim().toLowerCase();
    return points.filter((point) => {
      const matchClass = classFilter === 'all' ? true : point.referenceClass === classFilter;
      const matchSearch = keyword ? point.id.toLowerCase().includes(keyword) : true;
      return matchClass && matchSearch;
    });
  }, [classFilter, points, search]);

  return (
    <div className="space-y-4">
      <div>
        <h3 className="text-3xl font-semibold">Profiles</h3>
        <p className="text-slate-500">VH/VV/NDVI/LSWI time series per sampled point.</p>
      </div>
      <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
        <div className="flex flex-wrap gap-2">
          {FILTERS.map((filter) => (
            <button
              key={filter.id}
              type="button"
              className={cn(
                'rounded-full border px-3 py-1.5 text-sm',
                classFilter === filter.id
                  ? 'border-slate-800 bg-slate-800 text-white'
                  : 'border-slate-200 bg-white text-slate-600',
              )}
              onClick={() => setClassFilter(filter.id)}
            >
              {filter.label}
            </button>
          ))}
        </div>
        <Input
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search point ID"
          className="h-10 w-full max-w-xs"
        />
      </div>
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
        {filtered.map((point) => (
          <div
            key={point.id}
            className={cn(
              'rounded-xl',
              selectedPointId === point.id ? 'ring-2 ring-emerald-500 ring-offset-2 ring-offset-slate-50' : '',
            )}
            onClick={() => onSelectPoint(point.id)}
          >
            <ProfileCard point={point} onViewFullChart={setOpenPoint} />
          </div>
        ))}
      </div>
      <ProfileModal open={Boolean(openPoint)} point={openPoint} onOpenChange={(open) => !open && setOpenPoint(null)} />
    </div>
  );
}
