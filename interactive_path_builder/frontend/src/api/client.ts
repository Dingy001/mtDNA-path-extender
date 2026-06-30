/** API client for the mtDNA path extension backend. */

const BASE = '/api';

async function fetchJSON<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${url}`, init);
  if (!res.ok) throw new Error(`API error: ${res.status} ${res.statusText}`);
  return res.json();
}

export const api = {
  /** Auto-index the default data directory */
  autoIndex: () =>
    fetchJSON<{ status: string; project_id?: number; paths_indexed?: number }>(
      '/projects/auto-index',
      { method: 'POST' }
    ),

  /** Get the path DAG */
  getGraph: (projectId: number) =>
    fetchJSON<import('../types').GraphData>(`/projects/${projectId}/graph`),

  /** Get path details */
  getPath: (projectId: number, pathId: string) =>
    fetchJSON<import('../types').PathInfo>(`/projects/${projectId}/paths/${pathId}`),

  /** List all rounds for a path */
  getRounds: (projectId: number, pathId: string) =>
    fetchJSON<import('../types').RoundInfo[]>(`/projects/${projectId}/paths/${pathId}/rounds`),

  /** Get round detail with clip_summary and candidate_selection */
  getRoundDetail: (projectId: number, pathId: string, roundNo: number) =>
    fetchJSON<import('../types').RoundDetail>(
      `/projects/${projectId}/paths/${pathId}/rounds/${roundNo}`
    ),

  /** Get candidate reads for a round */
  getCandidates: (
    projectId: number,
    pathId: string,
    roundNo: number,
    sortBy = 'score',
    order = 'desc'
  ) =>
    fetchJSON<import('../types').Candidate[]>(
      `/projects/${projectId}/paths/${pathId}/rounds/${roundNo}/candidates?sort_by=${sortBy}&order=${order}`
    ),

  /** Preview stitch for a candidate */
  previewStitch: (projectId: number, pathId: string, roundNo: number, candidateId: number) =>
    fetchJSON<import('../types').StitchPreview>(
      `/projects/${projectId}/paths/${pathId}/rounds/${roundNo}/preview-stitch/${candidateId}`
    ),

  /** Build the asset URL */
  assetUrl: (assetId: string) => `${BASE}/assets/${assetId}`,

  // ── Demo A ───────────────────────────────────────────────────────

  /** Get terminal (completed/stopped) paths */
  getTerminalPaths: (projectId: number) =>
    fetchJSON<any[]>(`/projects/${projectId}/terminal-paths`),

  /** Get candidate selections for a round */
  getRoundSelections: (projectId: number, pathId: string, roundNo: number) =>
    fetchJSON<any[]>(`/projects/${projectId}/paths/${encodeURIComponent(pathId)}/rounds/${roundNo}/selections`),

  /** Regenerate BAM for a round (re-runs minimap2) */
  regenerateBam: (projectId: number, pathId: string, roundNo: number) =>
    fetchJSON<any>(`/projects/${projectId}/paths/${encodeURIComponent(pathId)}/rounds/${roundNo}/regenerate-bam`, { method: 'POST' }),
};
