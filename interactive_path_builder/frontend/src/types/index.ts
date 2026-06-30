/** API response types matching the backend models */

export interface Project {
  id: number;
  name: string;
  root_path: string;
  created_at: string;
}

export interface GraphNode {
  id: string;
  label: string;
  status: string;
  final_ref_len?: number;
  end_round?: number;
}

export interface GraphEdge {
  id: string;
  source: string;
  target: string;
  split_mode?: string;
  split_round?: number;
}

export interface GraphData {
  nodes: GraphNode[];
  edges: GraphEdge[];
}

export interface PathInfo {
  path_id: string;
  parent_path_id?: string;
  split_round?: number;
  split_mode?: string;
  split_clip_site?: string;
  start_round: number;
  current_round: number;
  status: string;
  final_ref_len?: number;
  end_round?: number;
}

export interface RoundInfo {
  path_id: string;
  round_no: number;
  ref_fa?: string;
  ref_fai?: string;
  bam?: string;
  bai?: string;
  has_clip_summary: boolean;
  has_candidates: boolean;
  accepted_rep_read?: string;
  round_dir_name?: string;
}

export interface RoundDetail extends RoundInfo {
  id: number;
  clip_summary: ClipSummary[];
  candidate_selection: CandidateSelection[];
}

export interface ClipSummary {
  metric: string;
  count?: number;
  ratio?: number;
}

export interface CandidateSelection {
  candidate_id: string;
  mode: string;
  source_clip_site?: string;
  rep_read?: string;
  tail_len?: number;
  ref_len?: number;
  strict_reads?: number;
  no_clip_reads?: number;
  clip_reads?: number;
  no_clip_ratio?: number;
  clip_ratio?: number;
  status?: string;
}

export interface Candidate {
  id: number;
  read_id: string;
  strand: string;
  read_len: number;
  read_start: number;
  read_end: number;
  ref_start: number;
  ref_end: number;
  nmatch: number;
  aln_len: number;
  mapq: number;
  identity: number;
  ref_suffix: number;
  read_prefix: number;
  tail_len: number;
  score: number;
  is_accepted: boolean;
  candidate_mode?: string;
}

export interface StitchPreview {
  current_ref_len: number;
  candidate_read_len: number;
  overlap_len: number;
  new_tail_len: number;
  new_ref_len: number;
  strand: string;
  identity: number;
  read_id: string;
  ref_start: number;
  ref_end: number;
}

