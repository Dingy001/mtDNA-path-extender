"""Auto multipath extension engine.
Iteratively extends mtDNA reference from a seed read, with automatic
branching on internal clip sites in the newly appended tail region.

Design principles:
- No mapping BAM — only parse SAM to extract read IDs and candidates
- Single stitch BAM — the only BAM retained, for IGV + clip detection
- remaining.txt propagation — each round only maps reads not yet explained
- Round naming: round0, round1, round2, round2_1 (branch), round2_2, etc.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from dataclasses import dataclass, field
from typing import Optional

import pysam
import re as _re

from extension import (
    MINIMAP2, SEQTK, THREADS,
    MAX_SUFFIX, MAX_PREFIX,
    init_seed_ref,
    parse_sam_with_pysam,
    sam_to_sorted_bam,
    stitch_read,
)

# ── Configuration ──────────────────────────────────────────────────────────

MAX_ROUNDS = 50
MAX_ACTIVE_PATHS = 200

# Clip site detection
CLIP_SITE_WINDOW = 100
CLIP_SITE_MIN_SUPPORT = 10
MIN_CLIP = 300                    # min soft/hard clip length to be a branch signal
INTERNAL_CLIP_MIN_FOR_BAM = 100   # min clip length to classify as "clip" read
TERMINAL_END_WINDOW = 1000        # clip within this of ref 3' end → terminal

# Candidate quality
CANDIDATE_MIN_STRICT_MAP_SUPPORT = 10
FINAL_MIN_NOCLIP_SUPPORT = 20

# Score caps
ALN_CAP = 10000
TAIL_CAP = 10000
IDENTITY_WEIGHT = 5000


# ── Helpers ────────────────────────────────────────────────────────────────

def _run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    """Run a command synchronously."""
    kwargs.setdefault("text", True)
    if "stdout" not in kwargs and "stderr" not in kwargs:
        kwargs.setdefault("capture_output", True)
    return subprocess.run(cmd, **kwargs)


def _read_fasta_seq(fa_path: str) -> str:
    """Read a FASTA file and return the sequence (concatenated, no header)."""
    seq_parts = []
    with open(fa_path) as f:
        for line in f:
            if line.startswith(">"):
                continue
            seq_parts.append(line.strip())
    return "".join(seq_parts)


def _read_read_ids(filepath: str) -> set[str]:
    """Read a file of read IDs (one per line)."""
    if not os.path.isfile(filepath):
        return set()
    with open(filepath) as f:
        return {line.strip() for line in f if line.strip()}


def _write_read_ids(filepath: str, ids: set[str]) -> None:
    """Write read IDs to file, one per line, sorted."""
    os.makedirs(os.path.dirname(filepath), exist_ok=True)
    with open(filepath, "w") as f:
        for rid in sorted(ids):
            f.write(f"{rid}\n")


def _write_json(filepath: str, data: dict) -> None:
    """Write JSON to file."""
    os.makedirs(os.path.dirname(filepath), exist_ok=True)
    with open(filepath, "w") as f:
        json.dump(data, f, indent=2, default=str)


def _read_json(filepath: str) -> dict | None:
    """Read JSON from file."""
    if not os.path.isfile(filepath):
        return None
    with open(filepath) as f:
        return json.load(f)


def _parse_cigar_for_clips(cigarstring: str | None, read_len: int = 0) -> dict:
    """Parse CIGAR string to extract clip information.
    Returns dict with: leading_clip, trailing_clip, ref_consumed, query_aligned.
    Both soft clip (S) and hard clip (H) are counted as clips.
    """
    result = {
        "leading_clip": 0,
        "trailing_clip": 0,
        "ref_consumed": 0,
        "query_aligned": 0,
    }
    if not cigarstring:
        return result

    import re
    ops = re.findall(r"(\d+)([MIDNSHPX=])", cigarstring)
    for length_str, op in ops:
        length = int(length_str)
        if op in ("S", "H"):
            if result["query_aligned"] == 0:
                result["leading_clip"] += length
            else:
                result["trailing_clip"] += length
        elif op in ("M", "=", "X"):
            result["ref_consumed"] += length
            result["query_aligned"] += length
        elif op == "I":
            result["query_aligned"] += length
        elif op == "D":
            result["ref_consumed"] += length

    return result


# ── Round 0: Seed Initialization ───────────────────────────────────────────

def init_round0(work_dir: str, fastq_path: str, seed_read_id: str,
                all_reads_path: str) -> dict:
    """Initialize round0 with seed reference.
    Writes: round0/ref.fa, summary.json, explained.txt, remaining.txt.

    Also generates all_reads.txt if it doesn't exist.
    """
    round_dir = os.path.join(work_dir, "round0")
    os.makedirs(round_dir, exist_ok=True)

    # Extract seed ref
    ref_path = init_seed_ref(fastq_path, seed_read_id, round_dir)
    ref_len = len(_read_fasta_seq(ref_path))

    # Generate all_reads.txt from FASTQ if needed
    if not os.path.isfile(all_reads_path) or os.path.getsize(all_reads_path) == 0:
        _generate_all_reads(fastq_path, all_reads_path)

    all_reads = _read_read_ids(all_reads_path)

    # explained = [seed_read]
    explained = {seed_read_id}
    _write_read_ids(os.path.join(round_dir, "explained.txt"), explained)

    # remaining = all_reads - seed_read
    remaining = all_reads - explained
    _write_read_ids(os.path.join(round_dir, "remaining.txt"), remaining)

    # summary
    summary = {
        "round": "round0",
        "seed_read": seed_read_id,
        "ref_fa": ref_path,
        "ref_len": ref_len,
        "explained_count": len(explained),
        "remaining_count": len(remaining),
    }
    _write_json(os.path.join(round_dir, "summary.json"), summary)

    return summary


def _generate_all_reads(fastq_path: str, output_path: str) -> None:
    """Extract all read IDs from a FASTQ file (supports .gz)."""
    import gzip
    opener = gzip.open if fastq_path.endswith(".gz") else open
    read_ids = []
    with opener(fastq_path, "rt") as f:
        for i, line in enumerate(f):
            if i % 4 == 0:  # header line
                read_id = line.strip().split()[0]
                if read_id.startswith("@"):
                    read_id = read_id[1:]
                read_ids.append(read_id)
    _write_read_ids(output_path, set(read_ids))


# ── Mapping Step ───────────────────────────────────────────────────────────

def run_mapping_round(round_dir: str, parent_ref_fa: str,
                      parent_remaining_path: str,
                      fastq_path: str) -> dict:
    """Run minimap2 mapping for a round.
    Maps only remaining reads against the parent ref.

    Writes: mapping/candidates.json, mapping/mapped_reads.txt,
            mapping/strict_reads.txt, mapping/_cache.json

    Returns summary dict.
    """
    mapping_dir = os.path.join(round_dir, "mapping")
    os.makedirs(mapping_dir, exist_ok=True)

    # Check cache
    cache_path = os.path.join(mapping_dir, "_cache.json")
    cached = _read_json(cache_path)
    if cached:
        return cached

    remaining_ids = _read_read_ids(parent_remaining_path)
    if not remaining_ids:
        return {
            "status": "no_remaining_reads",
            "total_mapped": 0,
            "strict_count": 0,
            "candidates": [],
        }

    # Write remaining IDs to a temp file for seqtk
    remaining_list = os.path.join(mapping_dir, "_remaining_list.txt")
    _write_read_ids(remaining_list, remaining_ids)

    # Extract reads from FASTQ
    subset_fq = os.path.join(mapping_dir, "_remaining_subset.fastq")
    cmd = [SEQTK, "subseq", fastq_path, remaining_list]
    with open(subset_fq, "w") as f:
        result = _run(cmd, stdout=f)
    if result.returncode != 0:
        raise RuntimeError(f"seqtk subseq failed: {result.stderr}")

    if not os.path.isfile(subset_fq) or os.path.getsize(subset_fq) == 0:
        return {
            "status": "no_remaining_reads",
            "total_mapped": 0,
            "strict_count": 0,
            "candidates": [],
        }

    # Run minimap2 with -a (SAM output)
    sam_path = os.path.join(mapping_dir, "_reads_vs_ref.sam")
    cmd = [
        MINIMAP2, "-t", str(THREADS), "-ax", "map-hifi",
        parent_ref_fa, subset_fq,
    ]
    with open(sam_path, "w") as f:
        result = _run(cmd, stdout=f, stderr=subprocess.PIPE, timeout=600)
    if result.returncode != 0:
        raise RuntimeError(f"minimap2 mapping failed: {result.stderr[:300]}")

    # Clean up subset FASTQ
    try:
        os.remove(subset_fq)
    except OSError:
        pass
    try:
        os.remove(remaining_list)
    except OSError:
        pass

    # Parse SAM
    all_mapped_set, candidates = parse_sam_with_pysam(
        sam_path, parent_ref_fa, MAX_SUFFIX, MAX_PREFIX,
    )

    # Write mapped_reads.txt (all aligned read IDs)
    _write_read_ids(os.path.join(mapping_dir, "mapped_reads.txt"), all_mapped_set)

    # Write strict_reads.txt (candidates meet suffix/prefix filter)
    strict_ids = {c["read_id"] for c in candidates}
    _write_read_ids(os.path.join(mapping_dir, "strict_reads.txt"), strict_ids)

    # Write candidates.json (top 100, with extra fields for stitch)
    top_candidates = candidates[:100]
    with open(os.path.join(mapping_dir, "candidates.json"), "w") as f:
        json.dump(top_candidates, f, indent=2, default=str)

    # Delete SAM
    try:
        os.remove(sam_path)
    except OSError:
        pass

    summary = {
        "status": "ok",
        "total_mapped": len(all_mapped_set),
        "strict_count": len(strict_ids),
        "candidate_count": len(candidates),
        "top_candidates": top_candidates,
    }

    # Cache
    _write_json(cache_path, summary)

    return summary


# ── Stitch Step ────────────────────────────────────────────────────────────

def run_stitch_round(round_dir: str, parent_ref_fa: str, fastq_path: str,
                     rep_read: dict, parent_remaining_path: str,
                     strict_read_ids: set[str]) -> dict:
    """Stitch selected candidate read to the reference.
    Steps:
    1. Stitch tail → new ref.fa
    2. Re-map mapped reads vs new ref → sorted.bam
    3. Classify reads: no-clip / terminal-clip / internal-clip
    4. Detect internal clip sites in new tail region
    5. Write explained.txt, remaining.txt, summary.json

    Args:
        rep_read: the selected candidate dict (from candidates.json)
        parent_remaining_path: path to parent's remaining.txt
        strict_read_ids: set of strict 3' read IDs from mapping

    Returns summary dict.
    """
    stitch_dir = os.path.join(round_dir, "stitch")
    os.makedirs(stitch_dir, exist_ok=True)

    parent_ref_len = len(_read_fasta_seq(parent_ref_fa))

    # Step 1: Stitch
    new_ref_path, stats = stitch_read(
        parent_ref_fa, fastq_path,
        rep_read["read_id"],
        rep_read["ref_start"],
        rep_read["ref_end"],
        rep_read["tail_len"],
        stitch_dir,
    )

    # Clean up temp file from stitch_read
    for tmp in ["selected_read.txt"]:
        tmp_path = os.path.join(stitch_dir, tmp)
        try:
            os.remove(tmp_path)
        except OSError:
            pass

    new_ref_len = stats["new_ref_len"]
    tail_region_start = parent_ref_len   # the newly appended tail starts here
    tail_region_end = new_ref_len

    # Write selected.txt
    with open(os.path.join(stitch_dir, "selected.txt"), "w") as f:
        f.write(f"{rep_read['read_id']}\n")

    # Step 2: Re-map all mapped reads vs new ref → sorted.bam
    mapping_dir = os.path.join(round_dir, "mapping")
    mapped_reads_path = os.path.join(mapping_dir, "mapped_reads.txt")
    mapped_ids = _read_read_ids(mapped_reads_path)

    bam_path = None
    bai_path = None
    clip_summary = {}
    no_clip_ids = set()
    terminal_clip_ids = set()
    internal_clip_ids = set()

    if mapped_ids:
        # Extract mapped reads from FASTQ
        mapped_list_path = os.path.join(stitch_dir, "_mapped_list.txt")
        _write_read_ids(mapped_list_path, mapped_ids)

        subset_fq = os.path.join(stitch_dir, "_mapped_subset.fastq")
        cmd = [SEQTK, "subseq", fastq_path, mapped_list_path]
        with open(subset_fq, "w") as f:
            _run(cmd, stdout=f)

        if os.path.isfile(subset_fq) and os.path.getsize(subset_fq) > 0:
            # Run minimap2
            post_sam = os.path.join(stitch_dir, "_post_stitch.sam")
            cmd = [
                MINIMAP2, "-t", str(THREADS), "-ax", "map-hifi",
                new_ref_path, subset_fq,
            ]
            with open(post_sam, "w") as f:
                _run(cmd, stdout=f, stderr=subprocess.PIPE, timeout=300)

            if os.path.isfile(post_sam) and os.path.getsize(post_sam) > 0:
                # Generate sorted BAM
                bam_path, bai_path = sam_to_sorted_bam(
                    post_sam, stitch_dir, filter_mapped=True,
                )

                # Step 3: Classify reads from the BAM
                clip_summary = _classify_reads_from_bam(
                    bam_path, new_ref_len, tail_region_start, strict_read_ids,
                )
                no_clip_ids = set(clip_summary.get("no_clip_reads", []))
                terminal_clip_ids = set(clip_summary.get("terminal_clip_reads", []))
                internal_clip_ids = set(clip_summary.get("clip_reads", []))

                # Delete SAM
                try:
                    os.remove(post_sam)
                except OSError:
                    pass

        # Clean up
        try:
            os.remove(subset_fq)
        except OSError:
            pass
        try:
            os.remove(mapped_list_path)
        except OSError:
            pass

    # Step 4: Detect clip sites in new tail (for branching)
    internal_clip_sites = []
    if bam_path:
        internal_clip_sites = _detect_clip_sites(
            bam_path, tail_region_start, new_ref_len,
        )

    # Step 5: Write explained.txt
    explained_ids = {rep_read["read_id"]} | no_clip_ids
    _write_read_ids(os.path.join(round_dir, "explained.txt"), explained_ids)

    # Write remaining.txt (parent remaining - explained)
    parent_remaining = _read_read_ids(parent_remaining_path)
    remaining = parent_remaining - explained_ids
    _write_read_ids(os.path.join(round_dir, "remaining.txt"), remaining)

    # Write summary.json
    summary = {
        "round": os.path.basename(round_dir),
        "parent_ref_fa": parent_ref_fa,
        "parent_ref_len": parent_ref_len,
        "rep_read": rep_read["read_id"],
        "tail_len": rep_read["tail_len"],
        "ref_len": new_ref_len,
        "total_mapped": len(mapped_ids),
        "strict_count": len(strict_read_ids),
        "no_clip_count": len(no_clip_ids),
        "terminal_clip_count": len(terminal_clip_ids),
        "internal_clip_count": len(internal_clip_ids),
        "explained_count": len(explained_ids),
        "remaining_count": len(remaining),
        "clip_sites": internal_clip_sites,
        "has_branch": len(internal_clip_sites) > 0,
        "bam": bam_path,
        "bai": bai_path,
        "ref_fa": new_ref_path,
    }
    _write_json(os.path.join(round_dir, "summary.json"), summary)

    return summary


# ── Clip Classification ────────────────────────────────────────────────────

def _classify_reads_from_bam(bam_path: str, ref_len: int,
                             tail_start: int,
                             strict_ids: set[str]) -> dict:
    """Classify reads from BAM into no-clip / terminal-clip / internal-clip.

    Only classifies reads that are in strict_ids (i.e. passed strict 3' filter).
    Returns dict with lists of read IDs.
    """
    no_clip = []
    terminal_clip = []
    internal_clip = []

    bamfile = pysam.AlignmentFile(bam_path, "rb")
    for read in bamfile.fetch():
        if read.is_unmapped:
            continue

        rid = read.query_name
        if rid not in strict_ids:
            continue

        cigar_info = _parse_cigar_for_clips(read.cigarstring, read.query_length or 0)
        leading = cigar_info["leading_clip"]
        trailing = cigar_info["trailing_clip"]

        has_clip = False
        is_internal = False

        # Leading clip site is at ref_start
        if leading >= INTERNAL_CLIP_MIN_FOR_BAM:
            has_clip = True
            # Only consider it internal if it's NOT in the terminal window
            # and it falls within the new tail region
            ref_pos = read.reference_start
            if ref_pos is not None and not _is_terminal(ref_pos, ref_len):
                is_internal = True

        # Trailing clip site is at ref_end
        if trailing >= INTERNAL_CLIP_MIN_FOR_BAM:
            has_clip = True
            ref_pos = read.reference_end
            if ref_pos is not None and not _is_terminal(ref_pos, ref_len):
                is_internal = True

        if is_internal:
            internal_clip.append(rid)
        elif has_clip:
            terminal_clip.append(rid)
        else:
            no_clip.append(rid)

    bamfile.close()

    return {
        "no_clip_reads": no_clip,
        "terminal_clip_reads": terminal_clip,
        "clip_reads": internal_clip,
    }


def _is_terminal(site_pos: int, ref_len: int) -> bool:
    """Check if a clip site is near the reference 3' end (terminal)."""
    return (ref_len - site_pos) <= TERMINAL_END_WINDOW


# ── Clip Site Detection for Branching ──────────────────────────────────────

def _detect_clip_sites(bam_path: str, tail_start: int,
                       ref_len: int) -> list[dict]:
    """Detect internal clip sites in the newly appended tail region.

    Only considers clip sites with site > tail_start (i.e. in new tail).
    Returns list of clip site dicts.
    """
    clip_records = []

    bamfile = pysam.AlignmentFile(bam_path, "rb")
    for read in bamfile.fetch():
        if read.is_unmapped or read.mapping_quality < 1:
            continue
        if not read.cigarstring:
            continue
        if (read.query_alignment_length or 0) < 1000:
            continue

        cigar_info = _parse_cigar_for_clips(read.cigarstring, read.query_length or 0)

        # Positive strand: only look at trailing soft clip
        # Negative strand: only look at leading soft clip
        # (replicates original script's directional handling)
        if not read.is_reverse:
            # Positive strand → trailing clip at ref_end
            clip_len = cigar_info["trailing_clip"]
            if clip_len < MIN_CLIP:
                continue
            site = read.reference_end
        else:
            # Negative strand → leading clip at ref_start
            clip_len = cigar_info["leading_clip"]
            if clip_len < MIN_CLIP:
                continue
            site = read.reference_start

        if site is None:
            continue

        # Must be in the new tail region AND not terminal
        if site <= tail_start:
            continue
        if _is_terminal(site, ref_len):
            continue

        clip_records.append({
            "read_id": read.query_name,
            "site": site,
            "clip_len": clip_len,
            "aln_len": read.query_alignment_length or 0,
            "mapq": read.mapping_quality,
            "strand": "-" if read.is_reverse else "+",
        })

    bamfile.close()

    if not clip_records:
        return []

    # Cluster by site within window
    sites = _cluster_clip_sites(clip_records)

    # Filter by support
    filtered = [s for s in sites if s["support"] >= CLIP_SITE_MIN_SUPPORT]

    # Sort by support descending
    filtered.sort(key=lambda s: s["support"], reverse=True)

    # Assign site IDs
    for i, s in enumerate(filtered):
        s["site_id"] = f"site_{i+1:04d}"

    return filtered


def _cluster_clip_sites(records: list[dict]) -> list[dict]:
    """Cluster clip records by site position within CLIP_SITE_WINDOW."""
    if not records:
        return []

    # Sort by site position
    sorted_recs = sorted(records, key=lambda r: r["site"])

    clusters = []
    current_cluster = [sorted_recs[0]]

    for rec in sorted_recs[1:]:
        cluster_center = sum(r["site"] for r in current_cluster) / len(current_cluster)
        if abs(rec["site"] - cluster_center) <= CLIP_SITE_WINDOW:
            current_cluster.append(rec)
        else:
            clusters.append(current_cluster)
            current_cluster = [rec]
    clusters.append(current_cluster)

    result = []
    for cluster in clusters:
        sites = [r["site"] for r in cluster]
        center = sum(sites) / len(sites)
        unique_reads = len({r["read_id"] for r in cluster})
        avg_clip_len = sum(r["clip_len"] for r in cluster) / len(cluster)

        result.append({
            "site_center": int(center),
            "support": unique_reads,
            "avg_clip_len": round(avg_clip_len, 1),
            "read_ids": list({r["read_id"] for r in cluster}),
        })

    return result


# ── Auto Run ────────────────────────────────────────────────────────────────

@dataclass
class PathState:
    """Tracks the state of one extension path."""
    path_id: str
    rounds: list[str] = field(default_factory=list)   # ["round0", "round1", ...]
    status: str = "active"
    stop_reason: str = ""


def auto_run(work_dir: str, fastq_path: str, seed_read_id: str,
             all_reads_path: str, start_round: int = 0,
             max_rounds: int = MAX_ROUNDS) -> dict:
    """Run the full automatic extension pipeline.

    Args:
        work_dir: root output directory
        fastq_path: path to FASTQ file
        seed_read_id: seed read ID
        all_reads_path: path to all_reads.txt (generated if missing)
        start_round: round to start from (0 = initialize seed)
        max_rounds: maximum rounds to run

    Returns summary of all paths.
    """
    os.makedirs(work_dir, exist_ok=True)

    # Initialize round0 if starting fresh
    if start_round == 0:
        init_round0(work_dir, fastq_path, seed_read_id, all_reads_path)
        start_round = 1

    # Active rounds: list of round names to process
    active_rounds: list[str] = [f"round{start_round}"]

    # Path tracking
    paths: dict[str, PathState] = {}
    path_counter = 0

    # Create root path
    path_counter += 1
    root_path = PathState(path_id=f"path{path_counter}", rounds=["round0"])
    paths[root_path.path_id] = root_path

    round_no = start_round
    while active_rounds and round_no <= max_rounds:
        next_active: list[str] = []

        for round_name in active_rounds:
            round_dir = os.path.join(work_dir, round_name)
            result = _process_one_round(
                round_dir, round_name, work_dir, fastq_path, all_reads_path,
            )

            if result.get("status") == "error":
                print(f"[auto] {round_name}: ERROR - {result.get('error')}")
                continue

            if result.get("has_branch"):
                # Spawn branch rounds
                branches = result.get("branches", [])
                for i, branch in enumerate(branches):
                    branch_round_name = f"{round_name}_{i+1}"
                    next_active.append(branch_round_name)
                    # Create child path
                    path_counter += 1
                    child = PathState(
                        path_id=f"path{path_counter}",
                        rounds=list(_get_parent_rounds(round_name, work_dir)) + [branch_round_name],
                        status="active",
                    )
                    paths[child.path_id] = child
            elif result.get("continue"):
                next_round_name = _next_round_name(round_name)
                next_active.append(next_round_name)
                # Update root path to include new round
                root_path.rounds.append(next_round_name)
            else:
                # Path stopped
                stop_reason = result.get("stop_reason", "UNKNOWN")
                root_path.status = "stopped"
                root_path.stop_reason = stop_reason

        active_rounds = next_active

        # Safety: cap active paths
        if len(active_rounds) > MAX_ACTIVE_PATHS:
            print(f"[auto] WARNING: {len(active_rounds)} active rounds, capping at {MAX_ACTIVE_PATHS}")
            active_rounds = active_rounds[:MAX_ACTIVE_PATHS]

        round_no += 1

    # Write path summaries
    paths_dir = os.path.join(work_dir, "paths")
    os.makedirs(paths_dir, exist_ok=True)
    for path in paths.values():
        _write_json(
            os.path.join(paths_dir, f"{path.path_id}.json"),
            {
                "id": path.path_id,
                "rounds": path.rounds,
                "final_round": path.rounds[-1] if path.rounds else None,
                "status": path.status,
                "stop_reason": path.stop_reason,
                "total_rounds": len(path.rounds),
            },
        )

    return {
        "total_paths": len(paths),
        "paths": [
            {"id": p.path_id, "rounds": p.rounds, "status": p.status}
            for p in paths.values()
        ],
    }


def _process_one_round(round_dir: str, round_name: str,
                       work_dir: str, fastq_path: str,
                       all_reads_path: str) -> dict:
    """Process a single round: mapping + stitch + branch detection.

    Returns dict with status, has_branch, branches, continue, stop_reason.
    """
    os.makedirs(round_dir, exist_ok=True)

    # Find parent round
    parent_round = _get_parent_round_name(round_name)
    if parent_round is None:
        return {"status": "error", "error": f"No parent for {round_name}"}

    parent_dir = os.path.join(work_dir, parent_round)
    parent_ref = os.path.join(parent_dir, "stitch", "ref.fa") \
        if parent_round != "round0" else os.path.join(parent_dir, "ref.fa")

    if not os.path.isfile(parent_ref):
        return {"status": "error", "error": f"Parent ref not found: {parent_ref}"}

    parent_remaining = os.path.join(parent_dir, "remaining.txt")
    if not os.path.isfile(parent_remaining):
        return {"status": "error", "error": f"Parent remaining not found: {parent_remaining}"}

    remaining_ids = _read_read_ids(parent_remaining)
    if not remaining_ids:
        return {
            "status": "stopped",
            "stop_reason": "STOP_NO_REMAINING_READS",
        }

    # Step 1: Mapping
    mapping_result = run_mapping_round(
        round_dir, parent_ref, parent_remaining, fastq_path,
    )

    if mapping_result.get("status") == "no_remaining_reads":
        return {
            "status": "stopped",
            "stop_reason": "STOP_NO_REMAINING_READS",
        }

    candidates = mapping_result.get("top_candidates", [])
    if not candidates:
        return {
            "status": "stopped",
            "stop_reason": "STOP_NO_RESCUE_CANDIDATE",
        }

    strict_ids = _read_read_ids(
        os.path.join(round_dir, "mapping", "strict_reads.txt"),
    )
    if not strict_ids:
        return {
            "status": "stopped",
            "stop_reason": "STOP_NO_STRICT_3PRIME",
        }

    # Step 2: Stitch with best candidate
    best = candidates[0]
    stitch_result = run_stitch_round(
        round_dir, parent_ref, fastq_path,
        best, parent_remaining, strict_ids,
    )

    clip_sites = stitch_result.get("clip_sites", [])
    if clip_sites:
        return {
            "status": "ok",
            "has_branch": True,
            "branches": [
                {"source_site": s["site_center"], "support": s["support"]}
                for s in clip_sites
            ],
            **stitch_result,
        }

    # No clip → round successful, continue to next round
    # Check no-clip support
    no_clip_count = stitch_result.get("no_clip_count", 0)
    if no_clip_count < FINAL_MIN_NOCLIP_SUPPORT:
        return {
            "status": "stopped",
            "stop_reason": "STOP_LOW_NOCLIP_SUPPORT",
            **stitch_result,
        }

    return {
        "status": "ok",
        "continue": True,
        **stitch_result,
    }


def _get_parent_round_name(round_name: str) -> str | None:
    """Get the parent round name.
    round1 → round0
    round2 → round1
    round2_1 → round2 (branch: strip _N suffix)
    """
    if round_name == "round0":
        return None
    # Check if it's a branch round
    if "_" in round_name:
        # round2_1 → round2
        parts = round_name.rsplit("_", 1)
        try:
            int(parts[1])  # validate it's a number suffix
            return parts[0]
        except ValueError:
            return None
    # Linear round: roundN → round{N-1}
    match = _re.match(r"round(\d+)$", round_name)
    if match:
        n = int(match.group(1))
        return f"round{n - 1}"
    return None


def _next_round_name(current: str) -> str:
    """Get the next linear round name."""
    match = _re.match(r"round(\d+)$", current)
    if match:
        return f"round{int(match.group(1)) + 1}"
    return f"{current}_next"


def _get_parent_rounds(round_name: str, work_dir: str) -> list[str]:
    """Traverse up the parent chain to collect all ancestor rounds."""
    rounds = []
    current = round_name
    while current:
        rounds.append(current)
        parent = _get_parent_round_name(current)
        if parent and os.path.isdir(os.path.join(work_dir, parent)):
            current = parent
        else:
            break
    # Include round0
    if "round0" not in rounds and os.path.isdir(os.path.join(work_dir, "round0")):
        rounds.append("round0")
    return list(reversed(rounds))
