import { Card } from '@/components/ui/card';
import { Label } from '@/components/ui/label';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import type { ValidationProject } from '@/features/validation/types/validation.types';

/** Same year range as Operations Dashboard Automated Execution Schedule. */
export function getOperationsDashboardYears(): number[] {
  const currentYear = new Date().getFullYear();
  const years: number[] = [];
  for (let year = currentYear; year >= 2017; year -= 1) {
    years.push(year);
  }
  return years;
}

type ValidationHeaderProps = {
  projects: ValidationProject[];
  districts?: string[];
  aoiId: string;
  year: number;
  yearOptions?: number[];
  collection: string;
  onAoiChange: (aoiId: string) => void;
  onYearChange: (year: number) => void;
  onCollectionChange: (collection: string) => void;
};

export default function ValidationHeader({
  projects,
  districts = [],
  aoiId,
  year,
  yearOptions,
  collection,
  onAoiChange,
  onYearChange,
  onCollectionChange,
}: ValidationHeaderProps) {
  const selected = projects.find((p) => p.id === aoiId || p.name === aoiId) || projects[0];
  const years = yearOptions?.length ? yearOptions : getOperationsDashboardYears();
  const collections = selected?.collections || ['S1 12d SG'];
  const aoiOptions = districts.length
    ? districts
    : projects.map((p) => p.name);

  const yearValue = years.includes(year) ? String(year) : String(years[0] ?? new Date().getFullYear());

  return (
    <Card className="border-slate-200 bg-white p-4 shadow-sm">
      <div className="flex flex-col gap-3 xl:flex-row xl:items-center xl:justify-between">
        <div className="grid w-full grid-cols-1 gap-3 sm:grid-cols-3">
          <div>
            <Label className="mb-1 block text-xs text-slate-500">AOI Selector</Label>
            <Select
              value={aoiOptions.includes(aoiId) ? aoiId : undefined}
              onValueChange={onAoiChange}
            >
              <SelectTrigger className="h-10">
                <SelectValue placeholder={aoiOptions.length ? 'Select AOI...' : 'Loading districts...'} />
              </SelectTrigger>
              <SelectContent>
                {aoiOptions.map((name) => (
                  <SelectItem key={name} value={name}>
                    {name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div>
            <Label className="mb-1 block text-xs text-slate-500">Year Selector</Label>
            <Select value={yearValue} onValueChange={(value) => onYearChange(Number(value))}>
              <SelectTrigger className="h-10">
                <SelectValue placeholder="Select year" />
              </SelectTrigger>
              <SelectContent>
                {years.map((optionYear) => (
                  <SelectItem key={optionYear} value={String(optionYear)}>
                    {optionYear}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div>
            <Label className="mb-1 block text-xs text-slate-500">Collection Selector</Label>
            <Select value={collection} onValueChange={onCollectionChange}>
              <SelectTrigger className="h-10">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {collections.map((item) => (
                  <SelectItem key={item} value={item}>
                    {item}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        </div>
        <div className="text-xs text-slate-500 xl:pl-6">
          <p>
            Version: <span className="font-semibold text-slate-700">{selected?.version || 'v1'}</span>
          </p>
          <p>
            Generated:{' '}
            <span className="font-semibold text-slate-700">{selected?.generatedAt || '-'}</span>
          </p>
        </div>
      </div>
    </Card>
  );
}
