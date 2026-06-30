"""Pydantic models for the mtDNA path extension tool."""

from __future__ import annotations

from pydantic import BaseModel
from typing import Optional


# ── Project ──────────────────────────────────────────────────────────

class ProjectIndexRequest(BaseModel):
    name: str
    root_path: str          # e.g. /home/yding/1_extend_tools/full_auto_forward
    fastq_path: str = ""


class ProjectOut(BaseModel):
    id: int
    name: str
    root_path: str
    created_at: str


# ── Path ─────────────────────────────────────────────────────────────

class PathOut(BaseModel):
    path_id: str
    parent_path_id: Optional[str]
    split_round: Optional[int]
    split_candidate: Optional[str]
    split_mode: Optional[str]
    split_clip_site: Optional[str]
    split_rep_read: Optional[str]
    start_round: int
    current_round: int
    status: str
    current_ref: Optional[str]
    final_ref_len: Optional[int]
    end_round: Optional[int]
    num_rounds: Optional[int]


# ── Graph (DAG) ──────────────────────────────────────────────────────

class GraphNode(BaseModel):
    id: str
    label: str
    status: str
    final_ref_len: Optional[int] = None
    end_round: Optional[int] = None


class GraphEdge(BaseModel):
    id: str
    source: str
    target: str
    split_mode: Optional[str] = None
    split_round: Optional[int] = None


class GraphOut(BaseModel):
    nodes: list[GraphNode]
    edges: list[GraphEdge]


# ── Round ────────────────────────────────────────────────────────────

class RoundOut(BaseModel):
    path_id: str
    round_no: int
    ref_fa: Optional[str]     # asset_id or file path
    bam: Optional[str]
    bai: Optional[str]
    has_clip_summary: bool = False
    has_candidates: bool = False
    accepted_rep_read: Optional[str] = None
    round_dir_name: Optional[str] = None


# ── Candidate ────────────────────────────────────────────────────────

class CandidateOut(BaseModel):
    id: int
    read_id: str
    strand: str
    read_len: int
    read_start: int
    read_end: int
    ref_start: int
    ref_end: int
    nmatch: int
    aln_len: int
    mapq: int
    identity: float
    ref_suffix: int
    read_prefix: int
    tail_len: int
    score: float = 0.0
    is_accepted: bool = False
    candidate_mode: Optional[str] = None


# ── Candidate Selection ──────────────────────────────────────────────

class CandidateSelectionOut(BaseModel):
    candidate_id: str
    mode: str
    source_clip_site: Optional[str]
    rep_read: Optional[str]
    tail_len: Optional[int]
    ref_len: Optional[int]
    strict_reads: Optional[int]
    no_clip_reads: Optional[int]
    clip_reads: Optional[int]
    no_clip_ratio: Optional[float]
    clip_ratio: Optional[float]
    status: Optional[str]


# ── Clip Summary ─────────────────────────────────────────────────────

class ClipSummaryOut(BaseModel):
    metric: str
    count: Optional[int] = None
    ratio: Optional[float] = None


# ── Stitch Preview ───────────────────────────────────────────────────

class StitchPreviewOut(BaseModel):
    current_ref_len: int
    candidate_read_len: int
    overlap_len: int
    new_tail_len: int
    new_ref_len: int
    strand: str
    identity: float
    read_id: str
    ref_start: int
    ref_end: int


