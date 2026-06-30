/** Global state management with Zustand. */

import { create } from 'zustand';
import type {
  GraphData,
  PathInfo,
  RoundInfo,
  RoundDetail,
  Candidate,
  StitchPreview,
} from '../types';

interface AppState {
  // Project
  projectId: number;
  setProjectId: (id: number) => void;

  // Graph
  graph: GraphData | null;
  setGraph: (g: GraphData) => void;

  // Selected path node
  selectedPathId: string | null;
  setSelectedPathId: (id: string | null) => void;

  // Selected round
  selectedRoundNo: number | null;
  setSelectedRoundNo: (no: number | null) => void;

  // Data
  pathInfo: PathInfo | null;
  setPathInfo: (p: PathInfo | null) => void;
  rounds: RoundInfo[];
  setRounds: (r: RoundInfo[]) => void;
  roundDetail: RoundDetail | null;
  setRoundDetail: (r: RoundDetail | null) => void;
  candidates: Candidate[];
  setCandidates: (c: Candidate[]) => void;
  stitchPreview: StitchPreview | null;
  setStitchPreview: (s: StitchPreview | null) => void;

  // IGV ready
  igvReady: boolean;
  setIgvReady: (v: boolean) => void;

  // Loading
  loading: boolean;
  setLoading: (v: boolean) => void;
  error: string | null;
  setError: (e: string | null) => void;

  // ── Stepper (Direction 4) ───────────────────────────────────────

  stepperPathId: string | null;
  setStepperPathId: (id: string | null) => void;
  stepperRounds: RoundInfo[];
  setStepperRounds: (r: RoundInfo[]) => void;
  stepperRoundNo: number;
  setStepperRoundNo: (n: number) => void;
  stepperRoundDetail: RoundDetail | null;
  setStepperRoundDetail: (d: RoundDetail | null) => void;
  stepperCandidates: Candidate[];
  setStepperCandidates: (c: Candidate[]) => void;

}

export const useStore = create<AppState>((set) => ({
  projectId: 1,
  setProjectId: (projectId) => set({ projectId }),

  graph: null,
  setGraph: (graph) => set({ graph }),

  selectedPathId: null,
  setSelectedPathId: (selectedPathId) =>
    set({
      selectedPathId,
      selectedRoundNo: null,
      roundDetail: null,
      candidates: [],
      stitchPreview: null,
      pathInfo: null,
      rounds: [],
    }),

  selectedRoundNo: null,
  setSelectedRoundNo: (selectedRoundNo) =>
    set({
      selectedRoundNo,
      roundDetail: null,
      candidates: [],
      stitchPreview: null,
    }),

  pathInfo: null,
  setPathInfo: (pathInfo) => set({ pathInfo }),
  rounds: [],
  setRounds: (rounds) => set({ rounds }),
  roundDetail: null,
  setRoundDetail: (roundDetail) => set({ roundDetail }),
  candidates: [],
  setCandidates: (candidates) => set({ candidates }),
  stitchPreview: null,
  setStitchPreview: (stitchPreview) => set({ stitchPreview }),

  igvReady: false,
  setIgvReady: (igvReady) => set({ igvReady }),

  loading: false,
  setLoading: (loading) => set({ loading }),
  error: null,
  setError: (error) => set({ error }),

  // ── Stepper (Direction 4) ───────────────────────────────────────

  stepperPathId: null,
  setStepperPathId: (stepperPathId) =>
    set({
      stepperPathId,
      stepperRoundNo: 0,
      stepperRoundDetail: null,
      stepperCandidates: [],
      stepperRounds: [],
    }),

  stepperRounds: [],
  setStepperRounds: (stepperRounds) => set({ stepperRounds }),

  stepperRoundNo: 0,
  setStepperRoundNo: (stepperRoundNo) =>
    set({ stepperRoundNo, stepperCandidates: [] }),

  stepperRoundDetail: null,
  setStepperRoundDetail: (stepperRoundDetail) => set({ stepperRoundDetail }),

  stepperCandidates: [],
  setStepperCandidates: (stepperCandidates) => set({ stepperCandidates }),

}));

/** Status color mapping for graph nodes */
export const STATUS_COLORS: Record<string, string> = {
  ACTIVE: '#4CAF50',
  BRANCHED: '#FF9800',
  STOP_LOW_NOCLIP_SUPPORT: '#f44336',
  STOP_UNRESOLVED_CLIP: '#E91E63',
  STOP_NO_RESCUE_TIER_CANDIDATE: '#9C27B0',
  STOP_NO_STRICT_3PRIME: '#795548',
  BRANCHED_STOP: '#FF5722',
};
