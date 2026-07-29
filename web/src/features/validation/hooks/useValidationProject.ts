import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { getValidationProjects } from '@/features/validation/api/validation.api';

export function useValidationProjects() {
  return useQuery({
    queryKey: ['validation', 'projects'],
    queryFn: getValidationProjects,
    staleTime: 5 * 60 * 1000,
    retry: 1,
  });
}

export function useValidationProject(projectId?: string | null) {
  const projectsQuery = useValidationProjects();
  const selectedProject = useMemo(() => {
    const projects = projectsQuery.data || [];
    if (!projects.length) return null;
    if (!projectId) return projects[0];
    return projects.find((p) => p.id === projectId || p.name === projectId) || projects[0];
  }, [projectsQuery.data, projectId]);

  return {
    ...projectsQuery,
    selectedProject,
  };
}
