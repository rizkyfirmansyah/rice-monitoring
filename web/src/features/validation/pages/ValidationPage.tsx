import { useEffect, useMemo, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { Alert } from '@/components/ui/alert';
import { AppToast } from '@/components/ui/app-toast';
import { useRole } from '@/context/RoleContext';
import ValidationHeader, {
  getOperationsDashboardYears,
} from '@/features/validation/components/ValidationHeader';
import ValidationSidebar, { type ValidationTabId } from '@/features/validation/components/ValidationSidebar';
import AccuracyTab from '@/features/validation/pages/AccuracyTab';
import ProfilesTab from '@/features/validation/pages/ProfilesTab';
import SampleAOITab from '@/features/validation/pages/SampleAOITab';
import { useValidationProject } from '@/features/validation/hooks/useValidationProject';
import { useRunAccuracyAssessment, useValidationJobStatus } from '@/features/validation/hooks/useValidationAccuracy';
import { useGenerateValidationSample } from '@/features/validation/hooks/useValidationSample';
import { useDistricts } from '@/features/validation/hooks/useDistricts';
import { normalizeValidationPoints } from '@/features/validation/api/validation.api';
import type { AccuracyStratifyBy, GenerateValidationSamplePayload, ValidationPoint } from '@/features/validation/types/validation.types';

const TAB_STORAGE_KEY = 'validation-active-tab';

type ValidationPageProps = {
  pipelineAoi?: string[];
  pipelineYears?: string | number;
  onPipelineYearsChange?: (years: string) => void;
};

/** Parse Ops Dashboard year field (single year or CSV); first valid year wins. */
function parsePipelineYear(value?: string | number): number {
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  const parsed = String(value || '')
    .split(',')
    .map((v) => Number(v.trim()))
    .filter((v) => Number.isFinite(v));
  return parsed[0] ?? new Date().getFullYear();
}

export default function ValidationPage({
  pipelineAoi = [],
  pipelineYears,
  onPipelineYearsChange,
}: ValidationPageProps) {
  const { role, roleName } = useRole();
  const denied = role === 'analyst' ? false : !['administrator'].includes(role);
  const deniedByName =
    typeof roleName === 'string' &&
    ['viewer', 'operator'].some((blocked) => roleName.toLowerCase().includes(blocked));
  if (denied || deniedByName) return null;

  const districtsQuery = useDistricts();
  const districtList = districtsQuery.data?.districts || [];

  const [activeTab, setActiveTab] = useState<ValidationTabId>(() => {
    const cached = localStorage.getItem(TAB_STORAGE_KEY);
    if (cached === 'sample-aoi' || cached === 'profiles' || cached === 'accuracy') return cached;
    return 'sample-aoi';
  });

  const defaultAoi = pipelineAoi?.[0] || districtList[0] || 'Tabanan';
  const [selectedAoi, setSelectedAoi] = useState<string>(defaultAoi);
  const projectsQuery = useValidationProject(selectedAoi);
  const selectedProject = projectsQuery.selectedProject;
  const opsYearOptions = useMemo(() => getOperationsDashboardYears(), []);
  const syncedPipelineYear = parsePipelineYear(pipelineYears);
  const [year, setYear] = useState<number>(syncedPipelineYear);
  const [collection, setCollection] = useState('S1 12d SG');
  const [sampleState, setSampleState] = useState<{ sampleId: string | null; points: ValidationPoint[] }>({
    sampleId: null,
    points: [],
  });
  const [selectedPointId, setSelectedPointId] = useState<string | null>(null);
  const [progress, setProgress] = useState(0);
  const [toast, setToast] = useState<{ open: boolean; type: string; message: string }>({
    open: false,
    type: 'info',
    message: '',
  });
  const [jobId, setJobId] = useState<string | null>(null);

  const generateSample = useGenerateValidationSample();
  const runAccuracyMutation = useRunAccuracyAssessment(sampleState.sampleId, selectedAoi, year);
  const jobQuery = useValidationJobStatus(jobId);

  useEffect(() => {
    localStorage.setItem(TAB_STORAGE_KEY, activeTab);
  }, [activeTab]);

  useEffect(() => {
    if (pipelineAoi?.[0]) {
      setSelectedAoi(pipelineAoi[0]);
      return;
    }
    if (!districtList.length) return;
    const matched = districtList.find(
      (name) => name.toLowerCase() === String(selectedAoi || '').toLowerCase(),
    );
    if (!matched) {
      setSelectedAoi(districtList[0]);
    } else if (matched !== selectedAoi) {
      setSelectedAoi(matched);
    }
  }, [pipelineAoi, districtList, selectedAoi]);

  // Keep Validation year in sync with Operations Dashboard Automated Execution Schedule.
  useEffect(() => {
    if (Number.isFinite(syncedPipelineYear) && syncedPipelineYear !== year) {
      setYear(syncedPipelineYear);
    }
  }, [syncedPipelineYear]);

  const handleYearChange = (nextYear: number) => {
    setYear(nextYear);
    onPipelineYearsChange?.(String(nextYear));
  };

  useEffect(() => {
    if (selectedProject?.collections?.[0]) {
      setCollection(selectedProject.collections[0]);
    }
  }, [selectedProject?.id]);

  const samplePayload = useMemo<GenerateValidationSamplePayload>(
    () => ({
      aoiId: selectedAoi,
      year,
      collection,
      sampleSize: 100,
      samplingMode: 'stratified',
      layer: 'phenology_timeseries',
    }),
    [collection, selectedAoi, year],
  );
  const [payloadState, setPayloadState] = useState(samplePayload);

  useEffect(() => {
    setPayloadState((prev) => ({ ...prev, aoiId: selectedAoi, year, collection }));
  }, [selectedAoi, year, collection]);

  const runSampleGeneration = async () => {
    try {
      const clampedSize = Math.max(100, Math.floor(Number(payloadState.sampleSize) || 100));
      const nextPayload = { ...payloadState, sampleSize: clampedSize };
      setPayloadState(nextPayload);
      setProgress(15);
      const response = await generateSample.mutateAsync(nextPayload);
      setProgress(100);
      setSampleState({
        sampleId: response.sampleId,
        points: normalizeValidationPoints(response.points || []),
      });
      setToast({ open: true, type: 'success', message: 'Validation sample generated.' });
    } catch (error: any) {
      setToast({ open: true, type: 'error', message: error?.message || 'Failed to generate sample.' });
      setProgress(0);
    }
  };

  const handleSelectPoint = (point: ValidationPoint) => {
    setSelectedPointId(point.id);
    setActiveTab('profiles');
  };

  const runAccuracy = async (payload: { sampleSize: number; stratifyBy: AccuracyStratifyBy }) => {
    try {
      const response = await runAccuracyMutation.mutateAsync(payload);
      if (response?.jobId) {
        setJobId(response.jobId);
      }
    } catch (error: any) {
      setToast({ open: true, type: 'error', message: error?.message || 'Failed to run accuracy assessment.' });
    }
  };

  if (projectsQuery.isLoading && districtsQuery.isLoading) {
    return (
      <div className="flex min-h-[280px] items-center justify-center">
        <Loader2 className="mr-2 h-5 w-5 animate-spin" /> Loading validation workspace...
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <ValidationHeader
        projects={projectsQuery.data || []}
        districts={districtList}
        aoiId={selectedAoi}
        year={year}
        yearOptions={opsYearOptions}
        collection={collection}
        onAoiChange={setSelectedAoi}
        onYearChange={handleYearChange}
        onCollectionChange={setCollection}
      />

      <div className="flex flex-col gap-4 md:flex-row md:items-start">
        <ValidationSidebar activeTab={activeTab} onChangeTab={setActiveTab} />
        <div className="min-w-0 flex-1 space-y-4">
          {!sampleState.points.length ? (
            <Alert variant="info">
              Select an AOI and Year from the header, then use <strong>Generate Sample</strong> to load validation points from step-3 phenology outputs.
            </Alert>
          ) : null}
          {activeTab === 'sample-aoi' ? (
            <SampleAOITab
              aoiName={selectedAoi}
              year={year}
              samplePayload={payloadState}
              points={sampleState.points}
              totalSampleSize={payloadState.sampleSize}
              progress={progress}
              generating={generateSample.isPending}
              onPayloadChange={setPayloadState}
              onGenerate={runSampleGeneration}
              onSelectPoint={handleSelectPoint}
            />
          ) : null}
          {activeTab === 'profiles' ? (
            <ProfilesTab
              points={sampleState.points}
              selectedPointId={selectedPointId}
              onSelectPoint={setSelectedPointId}
            />
          ) : null}
          {activeTab === 'accuracy' ? (
            <AccuracyTab
              points={sampleState.points}
              job={jobQuery.data || null}
              running={runAccuracyMutation.isPending || jobQuery.data?.status === 'running' || jobQuery.data?.status === 'pending'}
              onRun={runAccuracy}
            />
          ) : null}
        </div>
      </div>

      <AppToast
        open={toast.open}
        type={toast.type}
        message={toast.message}
        onClose={() => setToast((prev) => ({ ...prev, open: false }))}
      />
    </div>
  );
}
