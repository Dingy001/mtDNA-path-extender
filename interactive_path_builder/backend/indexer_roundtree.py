"""Data indexer for the roundtree format.
Each path is defined by a row in final_paths_visible_round_nodes.tsv,
with visible_round_dirs listing the round directories that belong to that path.
Rounds are shared across paths (DAG structure).
"""

from __future__ import annotations

import csv
import os
import re
from database import get_db


def _parse_tsv(path: str) -> list[dict]:
    if not os.path.isfile(path):
        return []
    with open(path, "r") as f:
        return [row for row in csv.DictReader(f, delimiter="\t")]


def _int(val: str, default: int = 0) -> int:
    try:
        return int(val)
    except (ValueError, TypeError):
        return default


def _make_asset_id(root_path: str, file_path: str) -> str:
    rel = os.path.relpath(file_path, root_path)
    return rel.replace(os.sep, "/")


def _read_file_text(path: str) -> str | None:
    """Read a text file's first line (e.g. rep_read.txt)."""
    if not os.path.isfile(path):
        return None
    try:
        with open(path) as f:
            return f.readline().strip()
    except OSError:
        return None


def _read_fa_length(path: str) -> int | None:
    """Count bases in a FASTA file (skip header)."""
    if not os.path.isfile(path):
        return None
    try:
        with open(path) as f:
            return sum(len(line.strip()) for line in f if not line.startswith(">"))
    except OSError:
        return None


async def index_roundtree_project(project_name: str, root_path: str, tsv_path: str) -> dict:
    """Index roundtree data into SQLite.

    Args:
        project_name: Display name for the project
        root_path: Root directory containing round_XX/ subdirectories
        tsv_path: Path to final_paths_visible_round_nodes.tsv
    """
    db = await get_db()
    try:
        # 1. Create project
        cursor = await db.execute(
            "INSERT INTO projects (name, root_path) VALUES (?, ?)",
            (project_name, root_path),
        )
        project_id = cursor.lastrowid

        # 2. Parse TSV
        tsv_rows = _parse_tsv(tsv_path)
        if not tsv_rows:
            return {"error": "No rows in TSV"}

        path_count = 0
        round_count = 0

        for row in tsv_rows:
            final_path = row["final_path"]  # e.g. path_001
            internal_id = row.get("internal_path_id", "")
            status = row.get("status", "STOP")
            end_round = _int(row.get("end_round", "0"))
            num_rounds = _int(row.get("num_rounds", "0"))
            visible_round_dirs = row.get("visible_round_dirs", "")

            if not visible_round_dirs:
                continue

            round_dirs = [d.strip() for d in visible_round_dirs.split(",") if d.strip()]

            # Determine parent by longest shared prefix with existing paths
            # (handled after all paths are inserted)

            # Insert path
            await db.execute(
                """INSERT INTO paths
                   (path_id, project_id, parent_path_id, split_round, status,
                    start_round, current_round, end_round, num_rounds)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    final_path,
                    project_id,
                    "NA",  # parent — computed separately
                    1,  # split_round — approximate
                    status,
                    0,
                    end_round,
                    end_round,
                    num_rounds,
                ),
            )
            path_count += 1

            # Find final ref length
            final_ref_len = 0

            # 3. Index each round directory for this path
            for idx, rd_name in enumerate(round_dirs):
                rd_path = os.path.join(root_path, rd_name)
                if not os.path.isdir(rd_path):
                    continue

                final_dir = os.path.join(rd_path, "final")
                if not os.path.isdir(final_dir):
                    continue

                ref_fa = None
                ref_fai = None
                bam = None
                bai = None

                # Index files in final/
                for fname in ("ref.fa", "ref.fa.fai",
                               "path_support_reads_vs_ref.bam",
                               "path_support_reads_vs_ref.bam.bai"):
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
                        elif fname == "path_support_reads_vs_ref.bam":
                            bam = asset_id
                        elif fname == "path_support_reads_vs_ref.bam.bai":
                            bai = asset_id

                # Read rep_read.txt
                rep_read = _read_file_text(os.path.join(final_dir, "rep_read.txt"))

                # Get ref length
                if ref_fa:
                    ref_path = os.path.join(root_path, ref_fa)
                    rlen = _read_fa_length(ref_path)
                    if rlen:
                        final_ref_len = rlen

                # Insert round (display round_no = position index in visible list)
                cursor = await db.execute(
                    """INSERT INTO rounds
                       (path_id, round_no, ref_fa, ref_fai, bam, bai,
                        accepted_rep_read, has_candidates)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        final_path,
                        idx,  # display position, not directory suffix
                        ref_fa,
                        ref_fai,
                        bam,
                        bai,
                        rep_read,
                        0,  # no candidate_selection.tsv in this format
                    ),
                )
                # Store the round dir name in the ref_fa path for reference
                # (we already have asset_id; dir name can be derived from it)
                round_count += 1

            # Update final_ref_len
            if final_ref_len > 0:
                await db.execute(
                    "UPDATE paths SET final_ref_len = ? WHERE path_id = ?",
                    (final_ref_len, final_path),
                )

            await db.commit()

        # 4. Build parent-child relationships
        # Strategy: for each path, find another path whose round list is the
        # longest proper prefix of this path's visible rounds
        # This requires re-reading all paths and their rounds
        cursor = await db.execute(
            "SELECT path_id FROM paths WHERE project_id = ?", (project_id,)
        )
        all_path_ids = [r["path_id"] for r in await cursor.fetchall()]

        # For each path, get its round dirs from the original TSV data
        # Build a map of path_id -> round_dirs_list
        path_rounds: dict[str, list[str]] = {}
        for row in tsv_rows:
            fp = row["final_path"]
            drs = [d.strip() for d in row.get("visible_round_dirs", "").split(",") if d.strip()]
            path_rounds[fp] = drs

        # For each path, find parent = path whose round list is longest prefix
        for fp in all_path_ids:
            my_rounds = path_rounds.get(fp, [])
            if len(my_rounds) <= 1:
                continue  # root-like, no parent

            best_parent = None
            best_len = 0
            for other in all_path_ids:
                if other == fp:
                    continue
                other_rounds = path_rounds.get(other, [])
                # other is a parent if its rounds are a prefix of ours
                if len(other_rounds) >= len(my_rounds):
                    continue  # parent must have fewer rounds
                if my_rounds[:len(other_rounds)] == other_rounds:
                    if len(other_rounds) > best_len:
                        best_len = len(other_rounds)
                        best_parent = other

            if best_parent:
                await db.execute(
                    """UPDATE paths SET parent_path_id = ?,
                       split_round = ?, split_mode = ?
                       WHERE path_id = ?""",
                    (best_parent, best_len - 1, "branch", fp),
                )

        await db.commit()

        return {
            "project_id": project_id,
            "paths_indexed": path_count,
            "rounds_indexed": round_count,
        }

    finally:
        await db.close()
