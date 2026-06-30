"""Data indexer: parse TSV files from full_auto_forward into SQLite."""

from __future__ import annotations

import asyncio
import csv
import os
import re

from database import get_db


# ── Helpers ──────────────────────────────────────────────────────────

def _parse_tsv(path: str) -> list[dict]:
    """Parse a TSV file into a list of dicts."""
    if not os.path.isfile(path):
        return []
    with open(path, "r") as f:
        reader = csv.DictReader(f, delimiter="\t")
        return [row for row in reader]


def _int(val: str, default: int = 0) -> int:
    try:
        return int(val)
    except (ValueError, TypeError):
        return default


def _float(val: str, default: float = 0.0) -> float:
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


def _opt(val: str) -> str | None:
    v = val.strip()
    return None if v in ("NA", "", "None") else v


def _parse_round_no(dirname: str) -> int | None:
    m = re.match(r"^round_(\d+)$", dirname)
    return int(m.group(1)) if m else None


# ── Scoring ──────────────────────────────────────────────────────────

def compute_score(row: dict) -> float:
    """Replicate the pipeline's candidate scoring logic."""
    identity = _float(row.get("identity", "0"))
    aln_len = _int(row.get("aln_len", "0"))
    tail_len = _int(row.get("tail_len", "0"))
    ref_suffix = _int(row.get("ref_suffix", "0"))
    read_prefix = _int(row.get("read_prefix", "0"))
    no_clip_reads = _int(row.get("no_clip_reads", "0"))
    clip_reads = _int(row.get("clip_reads", "0"))

    ref_suffix_penalty = min(ref_suffix, 10000)
    read_prefix_penalty = min(read_prefix, 10000)

    score = (
        identity * 5000
        + min(aln_len, 10000)
        + min(tail_len, 10000)
        - ref_suffix_penalty
        - read_prefix_penalty
        + no_clip_reads * 100
        - clip_reads * 20
    )
    return round(score, 2)


# ── Asset ID generation ──────────────────────────────────────────────

def _make_asset_id(root_path: str, file_path: str) -> str:
    """Create a stable asset ID from a file path relative to root."""
    rel = os.path.relpath(file_path, root_path)
    return rel.replace(os.sep, "/")


# ── Main indexer ─────────────────────────────────────────────────────

async def index_project(project_name: str, root_path: str) -> dict:
    """
    Index the full_auto_forward directory into SQLite.
    Returns summary of what was indexed.
    """
    db = await get_db()
    try:
        # 1. Create project
        cursor = await db.execute(
            "INSERT INTO projects (name, root_path) VALUES (?, ?)",
            (project_name, root_path),
        )
        project_id = cursor.lastrowid

        # 2. Parse path_registry.tsv
        registry_path = os.path.join(root_path, "path_registry.tsv")
        registry_rows = _parse_tsv(registry_path)

        # 3. Parse path_summary.tsv for additional fields
        summary_path = os.path.join(root_path, "path_summary.tsv")
        summary_rows = _parse_tsv(summary_path)
        summary_by_pid = {r["path_id"]: r for r in summary_rows}

        # 4. Insert paths (merge status from path_summary.tsv)
        path_count = 0
        for row in registry_rows:
            pid = row["path_id"]
            s = summary_by_pid.get(pid, {})

            # Use terminal status from summary when available (BRANCHED, STOP_*)
            # otherwise use registry status (ACTIVE)
            registry_status = row.get("status", "ACTIVE")
            summary_status = s.get("status", "")
            status = summary_status if summary_status else registry_status

            await db.execute(
                """INSERT INTO paths
                   (path_id, project_id, parent_path_id, split_round, split_candidate,
                    split_mode, split_clip_site, split_rep_read, start_round,
                    current_round, status, current_ref, final_ref_len, end_round, num_rounds)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    pid,
                    project_id,
                    _opt(row.get("parent_path_id", "")),
                    _int(row.get("split_round", "0")),
                    _opt(row.get("split_candidate", "")),
                    _opt(row.get("split_mode", "")),
                    _opt(row.get("split_clip_site", "")),
                    _opt(row.get("split_rep_read", "")),
                    _int(row.get("start_round", "0")),
                    _int(row.get("current_round", "0")),
                    status,
                    _opt(row.get("current_ref", "")),
                    _int(row.get("final_ref_len", "0")),
                    _int(s.get("end_round", "0")),
                    _int(s.get("num_rounds", "0")),
                ),
            )
            path_count += 1

        await db.commit()

        # 5. Index rounds and candidates (scan filesystem)
        paths_dir = os.path.join(root_path, "paths")
        round_count = 0
        candidate_count = 0

        for entry in sorted(os.listdir(paths_dir)):
            path_dir = os.path.join(paths_dir, entry)
            if not os.path.isdir(path_dir):
                continue
            if not re.match(r"^path_\d+$", entry):
                continue

            # Check this path exists in registry
            cursor = await db.execute("SELECT 1 FROM paths WHERE path_id = ?", (entry,))
            if not await cursor.fetchone():
                continue

            round_dirs = sorted(
                d for d in os.listdir(path_dir)
                if os.path.isdir(os.path.join(path_dir, d)) and _parse_round_no(d) is not None
            )

            for rd in round_dirs:
                round_no = _parse_round_no(rd)
                round_path = os.path.join(path_dir, rd)

                # Detect files
                final_dir = os.path.join(round_path, "final")
                base_dir = os.path.join(round_path, "base")

                ref_fa = None
                ref_fai = None
                bam = None
                bai = None

                if os.path.isdir(final_dir):
                    for fname in ("ref.fa", "ref.fa.fai", "strict_reads_vs_ref.bam", "strict_reads_vs_ref.bam.bai"):
                        fpath = os.path.join(final_dir, fname)
                        if os.path.isfile(fpath):
                            asset_id = _make_asset_id(root_path, fpath)
                            await db.execute(
                                "INSERT OR REPLACE INTO assets (asset_id, file_path, file_size) VALUES (?, ?, ?)",
                                (asset_id, fpath, os.path.getsize(fpath)),
                            )
                            if fname == "ref.fa":
                                ref_fa = asset_id
                            elif fname == "ref.fa.fai":
                                ref_fai = asset_id
                            elif fname == "strict_reads_vs_ref.bam":
                                bam = asset_id
                            elif fname == "strict_reads_vs_ref.bam.bai":
                                bai = asset_id

                # Insert round
                cursor = await db.execute(
                    """INSERT INTO rounds
                       (path_id, round_no, ref_fa, ref_fai, bam, bai)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (entry, round_no, ref_fa, ref_fai, bam, bai),
                )
                round_id = cursor.lastrowid
                round_count += 1

                # Parse candidate_selection.tsv
                cs_path = os.path.join(round_path, "candidate_selection.tsv")
                cs_rows = _parse_tsv(cs_path)
                for cr in cs_rows:
                    await db.execute(
                        """INSERT INTO candidate_selections
                           (round_id, candidate_id, mode, source_clip_site, rep_read,
                            tail_len, ref_len, strict_reads, no_clip_reads, clip_reads,
                            no_clip_ratio, clip_ratio, status)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            round_id,
                            cr.get("candidate_id", ""),
                            cr.get("mode", ""),
                            _opt(cr.get("source_clip_site", "")),
                            _opt(cr.get("rep_read", "")),
                            _int(cr.get("tail_len", "0")),
                            _int(cr.get("ref_len", "0")),
                            _int(cr.get("strict_reads", "0")),
                            _int(cr.get("no_clip_reads", "0")),
                            _int(cr.get("clip_reads", "0")),
                            _float(cr.get("no_clip_ratio", "0")),
                            _float(cr.get("clip_ratio", "0")),
                            _opt(cr.get("status", "")),
                        ),
                    )
                    await db.execute(
                        "UPDATE rounds SET has_candidates = 1 WHERE id = ?",
                        (round_id,),
                    )

                # Parse extension_rank.strict_3prime.tsv
                ext_path = os.path.join(base_dir, "extension_rank.strict_3prime.tsv")
                ext_rows = _parse_tsv(ext_path)
                for er in ext_rows:
                    score = compute_score(er)
                    await db.execute(
                        """INSERT INTO candidates
                           (round_id, read_id, strand, read_len, read_start, read_end,
                            ref_start, ref_end, nmatch, aln_len, mapq, identity,
                            ref_suffix, read_prefix, tail_len, score)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            round_id,
                            er.get("read_id", ""),
                            er.get("strand", "+"),
                            _int(er.get("read_len", "0")),
                            _int(er.get("read_start", "0")),
                            _int(er.get("read_end", "0")),
                            _int(er.get("ref_start", "0")),
                            _int(er.get("ref_end", "0")),
                            _int(er.get("nmatch", "0")),
                            _int(er.get("aln_len", "0")),
                            _int(er.get("mapq", "0")),
                            _float(er.get("identity", "0")),
                            _int(er.get("ref_suffix", "0")),
                            _int(er.get("read_prefix", "0")),
                            _int(er.get("tail_len", "0")),
                            score,
                        ),
                    )
                    candidate_count += 1

                # Mark accepted read in candidates
                cs_header = {}
                for cr in cs_rows:
                    if cr.get("rep_read") and cr.get("rep_read") not in ("NA", ""):
                        await db.execute(
                            "UPDATE candidates SET is_accepted = 1, candidate_mode = ? WHERE round_id = ? AND read_id = ?",
                            (cr.get("mode", ""), round_id, cr["rep_read"]),
                        )

                # Parse clip_summary.tsv
                clip_path = os.path.join(final_dir, "clip_summary.tsv")
                clip_rows = _parse_tsv(clip_path)
                for clr in clip_rows:
                    await db.execute(
                        "INSERT INTO clip_summaries (round_id, metric, count, ratio) VALUES (?, ?, ?, ?)",
                        (
                            round_id,
                            clr.get("metric", ""),
                            _int(clr.get("count", "0")),
                            _float(clr.get("ratio", "0")),
                        ),
                    )
                    await db.execute(
                        "UPDATE rounds SET has_clip_summary = 1 WHERE id = ?",
                        (round_id,),
                    )

                await db.commit()

        await db.commit()
        return {
            "project_id": project_id,
            "paths_indexed": path_count,
            "rounds_indexed": round_count,
            "candidates_indexed": candidate_count,
        }

    finally:
        await db.close()


async def check_indexed(project_id: int) -> dict:
    """Check if a project has been indexed and return summary."""
    db = await get_db()
    try:
        cursor = await db.execute("SELECT name, root_path FROM projects WHERE id = ?", (project_id,))
        project = await cursor.fetchone()
        if not project:
            return {"exists": False}

        cursor = await db.execute("SELECT COUNT(*) FROM paths WHERE project_id = ?", (project_id,))
        paths = (await cursor.fetchone())[0]
        cursor = await db.execute("SELECT COUNT(*) FROM rounds WHERE id IN (SELECT id FROM paths WHERE project_id = ?)", (project_id,))
        rounds = (await cursor.fetchone())[0]
        cursor = await db.execute("SELECT COUNT(*) FROM candidates WHERE round_id IN (SELECT id FROM rounds WHERE path_id IN (SELECT path_id FROM paths WHERE project_id = ?))", (project_id,))
        candidates = (await cursor.fetchone())[0]

        return {
            "exists": True,
            "name": project["name"],
            "root_path": project["root_path"],
            "paths": paths,
            "rounds": rounds,
            "candidates": candidates,
        }
    finally:
        await db.close()
