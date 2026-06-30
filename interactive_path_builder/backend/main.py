"""FastAPI main application for the interactive mtDNA path extension tool."""

from __future__ import annotations

import os
import subprocess
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware

from assets import stream_asset
from database import get_db, init_db
from indexer import index_project
from indexer_roundtree import index_roundtree_project
from models import (
    CandidateOut,
    ClipSummaryOut,
    GraphEdge,
    GraphNode,
    GraphOut,
    PathOut,
    ProjectIndexRequest,
    ProjectOut,
    RoundOut,
    StitchPreviewOut,
)

DATA_ROOT = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "../../full_auto_forward")
)
ROUNDTREE_DATA_ROOT = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "../../roundtree_data")
)
ROUNDTREE_TSV = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "../../final_paths_visible_round_nodes.tsv")
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    yield


app = FastAPI(
    title="mtDNA Path Extender",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── Health ───────────────────────────────────────────────────────────

@app.get("/api/health")
async def health():
    return {"status": "ok"}


# ── Project Indexing ─────────────────────────────────────────────────

@app.post("/api/projects/index")
async def api_index_project(req: ProjectIndexRequest):
    """Index a full_auto_forward directory into SQLite."""
    root = os.path.abspath(req.root_path)
    if not os.path.isdir(root):
        raise HTTPException(400, f"Directory not found: {root}")
    summary = await index_project(req.name, root)
    return summary


@app.get("/api/projects")
async def list_projects():
    """List all indexed projects."""
    db = await get_db()
    try:
        cursor = await db.execute("SELECT * FROM projects ORDER BY id DESC")
        rows = await cursor.fetchall()
        return [
            ProjectOut(
                id=r["id"],
                name=r["name"],
                root_path=r["root_path"],
                created_at=r["created_at"],
            )
            for r in rows
        ]
    finally:
        await db.close()


@app.post("/api/projects/auto-index")
async def auto_index():
    """Auto-index the default data directory if not already indexed.
    Prefers roundtree data if available, otherwise indexes full_auto_forward.
    """
    db = await get_db()
    try:
        cursor = await db.execute("SELECT COUNT(*) FROM projects")
        count = (await cursor.fetchone())[0]
        if count > 0:
            cursor = await db.execute("SELECT id, name FROM projects ORDER BY id DESC LIMIT 1")
            row = await cursor.fetchone()
            return {"status": "already_indexed", "project_id": row["id"], "name": row["name"]}
    finally:
        await db.close()

    # Prefer roundtree data if available (newer, more complete)
    if os.path.isdir(ROUNDTREE_DATA_ROOT) and os.path.isfile(ROUNDTREE_TSV):
        summary = await index_roundtree_project("roundtree_36_paths", ROUNDTREE_DATA_ROOT, ROUNDTREE_TSV)
        return {"status": "indexed", "format": "roundtree", **summary}

    if not os.path.isdir(DATA_ROOT):
        raise HTTPException(400, f"Default data directory not found: {DATA_ROOT}")

    summary = await index_project("full_auto_forward", DATA_ROOT)
    return {"status": "indexed", "format": "full_auto_forward", **summary}


# ── Path Graph ───────────────────────────────────────────────────────

@app.get("/api/projects/{project_id}/graph", response_model=GraphOut)
async def get_graph(project_id: int):
    """Return the path DAG (nodes + edges) for display in React Flow."""
    db = await get_db()
    try:
        # Get all paths for this project
        cursor = await db.execute(
            "SELECT * FROM paths WHERE project_id = ?",
            (project_id,),
        )
        path_rows = await cursor.fetchall()

        nodes = []
        edges = []
        for row in path_rows:
            nodes.append(
                GraphNode(
                    id=row["path_id"],
                    label=row["path_id"],
                    status=row["status"],
                    final_ref_len=row["final_ref_len"],
                    end_round=row["end_round"] or row["current_round"],
                )
            )
            parent = row["parent_path_id"]
            if parent and parent != "NA":
                edges.append(
                    GraphEdge(
                        id=f"{parent}->{row['path_id']}",
                        source=parent,
                        target=row["path_id"],
                        split_mode=row["split_mode"],
                        split_round=row["split_round"],
                    )
                )

        return GraphOut(nodes=nodes, edges=edges)
    finally:
        await db.close()


# ── Terminal Paths ────────────────────────────────────────────────────

@app.get("/api/projects/{project_id}/terminal-paths")
async def get_terminal_paths(project_id: int):
    """Return terminal (completed/stopped) paths sorted by ref length."""
    db = await get_db()
    try:
        cursor = await db.execute(
            """SELECT * FROM paths
               WHERE project_id = ? AND status != 'ACTIVE'
               ORDER BY final_ref_len DESC""",
            (project_id,),
        )
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]
    finally:
        await db.close()


# ── Round Candidates (from candidate_selection TSV) ───────────────────

@app.get("/api/projects/{project_id}/paths/{path_id}/rounds/{round_no}/selections")
async def get_round_selections(project_id: int, path_id: str, round_no: int):
    """Get candidate_selection data for a round (from candidate_selection.tsv)."""
    db = await get_db()
    try:
        cursor = await db.execute(
            """SELECT r.id as round_id FROM rounds r
               JOIN paths p ON r.path_id = p.path_id
               WHERE r.path_id = ? AND r.round_no = ? AND p.project_id = ?""",
            (path_id, round_no, project_id),
        )
        round_row = await cursor.fetchone()
        if not round_row:
            raise HTTPException(404, f"Round {round_no} not found")

        cursor = await db.execute(
            "SELECT * FROM candidate_selections WHERE round_id = ? ORDER BY no_clip_reads DESC",
            (round_row["round_id"],),
        )
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]
    finally:
        await db.close()


# ── Path Details ─────────────────────────────────────────────────────

@app.get("/api/projects/{project_id}/paths/{path_id}", response_model=PathOut)
async def get_path(project_id: int, path_id: str):
    """Get details for a single path."""
    db = await get_db()
    try:
        cursor = await db.execute(
            "SELECT * FROM paths WHERE path_id = ? AND project_id = ?",
            (path_id, project_id),
        )
        row = await cursor.fetchone()
        if not row:
            raise HTTPException(404, f"Path {path_id} not found")
        return PathOut(**dict(row))
    finally:
        await db.close()


# ── Rounds ───────────────────────────────────────────────────────────

@app.get("/api/projects/{project_id}/paths/{path_id}/rounds")
async def get_rounds(project_id: int, path_id: str):
    """List all rounds for a path."""
    db = await get_db()
    try:
        cursor = await db.execute(
            """SELECT r.* FROM rounds r
               JOIN paths p ON r.path_id = p.path_id
               WHERE r.path_id = ? AND p.project_id = ?
               ORDER BY r.round_no""",
            (path_id, project_id),
        )
        rows = await cursor.fetchall()
        return [
            RoundOut(
                path_id=r["path_id"],
                round_no=r["round_no"],
                ref_fa=r["ref_fa"],
                bam=r["bam"],
                bai=r["bai"],
                has_clip_summary=bool(r["has_clip_summary"]),
                has_candidates=bool(r["has_candidates"]),
                accepted_rep_read=r["accepted_rep_read"],
            )
            for r in rows
        ]
    finally:
        await db.close()


@app.get("/api/projects/{project_id}/paths/{path_id}/rounds/{round_no}")
async def get_round_detail(project_id: int, path_id: str, round_no: int):
    """Get detailed information for a specific round.
    Also pre-loads BAM/BAI files into the memory cache for fast IGV serving.
    """
    db = await get_db()
    try:
        cursor = await db.execute(
            """SELECT r.* FROM rounds r
               JOIN paths p ON r.path_id = p.path_id
               WHERE r.path_id = ? AND r.round_no = ? AND p.project_id = ?""",
            (path_id, round_no, project_id),
        )
        row = await cursor.fetchone()
        if not row:
            raise HTTPException(404, f"Round {round_no} not found for path {path_id}")

        result = dict(row)

        # Pre-load BAM/BAI into memory cache for fast IGV serving
        if row["bam"]:
            await _preload_bam_asset(db, row["bam"])
        if row["bai"]:
            await _preload_bam_asset(db, row["bai"])
        if row["ref_fa"]:
            await _preload_bam_asset(db, row["ref_fa"])

        # Get clip summary
        cursor = await db.execute(
            "SELECT * FROM clip_summaries WHERE round_id = ?",
            (row["id"],),
        )
        result["clip_summary"] = [
            ClipSummaryOut(**dict(cr)) for cr in await cursor.fetchall()
        ]

        # Get candidate selection
        cursor = await db.execute(
            "SELECT * FROM candidate_selections WHERE round_id = ?",
            (row["id"],),
        )
        from models import CandidateSelectionOut
        result["candidate_selection"] = [
            CandidateSelectionOut(**dict(cr)) for cr in await cursor.fetchall()
        ]

        return result
    finally:
        await db.close()

@app.get("/api/projects/{project_id}/paths/{path_id}/rounds/{round_no}/candidates")
async def get_candidates(
    project_id: int,
    path_id: str,
    round_no: int,
    sort_by: str = Query("score", description="Sort field"),
    order: str = Query("desc", description="Sort order: asc or desc"),
):
    """Get candidate reads for a round, sorted by score."""
    db = await get_db()
    try:
        cursor = await db.execute(
            """SELECT r.id as round_id FROM rounds r
               JOIN paths p ON r.path_id = p.path_id
               WHERE r.path_id = ? AND r.round_no = ? AND p.project_id = ?""",
            (path_id, round_no, project_id),
        )
        round_row = await cursor.fetchone()
        if not round_row:
            raise HTTPException(404, f"Round {round_no} not found for path {path_id}")

        allowed_sorts = {"score", "tail_len", "identity", "aln_len", "mapq"}
        if sort_by not in allowed_sorts:
            sort_by = "score"
        direction = "DESC" if order == "desc" else "ASC"

        cursor = await db.execute(
            f"""SELECT * FROM candidates
                WHERE round_id = ?
                ORDER BY {sort_by} {direction}""",
            (round_row["round_id"],),
        )
        rows = await cursor.fetchall()
        return [CandidateOut(**dict(r)) for r in rows]
    finally:
        await db.close()


# ── BAM Regeneration ──────────────────────────────────────────────────

@app.post("/api/projects/{project_id}/paths/{path_id}/rounds/{round_no}/regenerate-bam")
async def regenerate_bam(project_id: int, path_id: str, round_no: int):
    """Regenerate the BAM file for a round by re-running minimap2.
    Uses the round's ref.fa and all_mapped_reads.txt.
    """
    db = await get_db()
    try:
        # Get project root path
        cursor = await db.execute("SELECT root_path FROM projects WHERE id = ?", (project_id,))
        proj_row = await cursor.fetchone()
        if not proj_row:
            raise HTTPException(404, "Project not found")
        root_path = proj_row["root_path"]

        # Get round info
        cursor = await db.execute(
            """SELECT r.* FROM rounds r
               JOIN paths p ON r.path_id = p.path_id
               WHERE r.path_id = ? AND r.round_no = ? AND p.project_id = ?""",
            (path_id, round_no, project_id),
        )
        round_row = await cursor.fetchone()
        if not round_row:
            raise HTTPException(404, f"Round {round_no} not found")

        # Resolve file paths
        round_path = os.path.join(root_path, "paths", path_id, f"round_{round_no:02d}")
        final_dir = os.path.join(round_path, "final")
        ref_fa = os.path.join(final_dir, "ref.fa")
        reads_txt = os.path.join(final_dir, "all_mapped_reads.txt")

        if not os.path.isfile(ref_fa):
            raise HTTPException(400, f"ref.fa not found: {ref_fa}")
        if not os.path.isfile(reads_txt):
            # Fall back to strict_reads.txt or no_clip_reads.txt
            for alt in ("strict_reads.txt", "no_clip_reads.txt"):
                alt_path = os.path.join(final_dir, alt)
                if os.path.isfile(alt_path):
                    reads_txt = alt_path
                    break
            else:
                raise HTTPException(400, "No reads list found (all_mapped_reads.txt, strict_reads.txt, no_clip_reads.txt)")

        # Check if BAM already exists
        bam_path = os.path.join(final_dir, "strict_reads_vs_ref.bam")
        bai_path = bam_path + ".bai"
        if os.path.isfile(bam_path) and os.path.isfile(bai_path):
            return {"status": "ok", "bam": bam_path, "bai": bai_path, "regenerated": False}

        # Extract reads from FASTQ
        seqtk = os.path.expanduser("~/.local/bin/seqtk")
        subset_fq = os.path.join(final_dir, "_regenerate_subset.fastq")
        with open(subset_fq, "w") as f:
            result = subprocess.run(
                [seqtk, "subseq", FASTQ_PATH, reads_txt],
                stdout=f, stderr=subprocess.PIPE, text=True,
            )

        if not os.path.isfile(subset_fq) or os.path.getsize(subset_fq) == 0:
            raise HTTPException(500, "Failed to extract reads from FASTQ")

        # Run minimap2
        sam_path = os.path.join(final_dir, "_regenerate.sam")
        cmd = [
            os.path.expanduser("~/.local/bin/minimap2"),
            "-t", "4", "-ax", "map-hifi", ref_fa, subset_fq,
        ]
        with open(sam_path, "w") as f:
            result = subprocess.run(cmd, stdout=f, stderr=subprocess.PIPE, text=True, timeout=600)
        if result.returncode != 0:
            raise HTTPException(500, f"minimap2 failed: {result.stderr[:300]}")

        # Generate sorted BAM
        from extension import sam_to_sorted_bam
        bam_path, bai_path = sam_to_sorted_bam(sam_path, final_dir, filter_mapped=True)

        # Clean up
        for tmp in [sam_path, subset_fq]:
            try:
                os.remove(tmp)
            except OSError:
                pass

        # Update database
        import hashlib
        for fpath, fname in [(bam_path, "strict_reads_vs_ref.bam"), (bai_path, "strict_reads_vs_ref.bam.bai")]:
            if os.path.isfile(fpath):
                asset_id = os.path.relpath(fpath, root_path).replace(os.sep, "/")
                await db.execute(
                    "INSERT OR REPLACE INTO assets (asset_id, file_path, file_size) VALUES (?, ?, ?)",
                    (asset_id, fpath, os.path.getsize(fpath)),
                )
                if fname == "strict_reads_vs_ref.bam":
                    await db.execute(
                        "UPDATE rounds SET bam = ? WHERE id = ?",
                        (asset_id, round_row["id"]),
                    )
                elif fname == "strict_reads_vs_ref.bam.bai":
                    await db.execute(
                        "UPDATE rounds SET bai = ? WHERE id = ?",
                        (asset_id, round_row["id"]),
                    )
        await db.commit()

        return {"status": "ok", "bam": bam_path, "bai": bai_path, "regenerated": True}
    finally:
        await db.close()


# ── Stitch Preview ───────────────────────────────────────────────────

@app.get("/api/projects/{project_id}/paths/{path_id}/rounds/{round_no}/preview-stitch/{candidate_id}")
async def preview_stitch(
    project_id: int,
    path_id: str,
    round_no: int,
    candidate_id: int,
):
    """Preview what a stitched sequence would look like."""
    db = await get_db()
    try:
        cursor = await db.execute(
            "SELECT * FROM candidates WHERE id = ?",
            (candidate_id,),
        )
        row = await cursor.fetchone()
        if not row:
            raise HTTPException(404, f"Candidate {candidate_id} not found")

        # current ref length from the round
        cursor = await db.execute(
            """SELECT r.round_no, r.ref_fa FROM rounds r
               JOIN paths p ON r.path_id = p.path_id
               WHERE r.path_id = ? AND r.round_no = ? AND p.project_id = ?""",
            (path_id, round_no, project_id),
        )
        round_row = await cursor.fetchone()
        current_ref_len = 0
        if round_row and round_row["ref_fa"]:
            asset_path = await _resolve_asset(db, round_row["ref_fa"])
            if asset_path and os.path.isfile(asset_path):
                cursor2 = await db.execute(
                    "SELECT file_size FROM assets WHERE asset_id = ?",
                    (round_row["ref_fa"],),
                )
                asset_row = await cursor2.fetchone()
                if asset_row:
                    current_ref_len = asset_row["file_size"]

        candidate_read_len = row["read_len"]
        overlap_len = max(0, row["ref_end"] - row["ref_start"])
        new_tail_len = row["tail_len"]
        new_ref_len = current_ref_len + new_tail_len

        return StitchPreviewOut(
            current_ref_len=current_ref_len,
            candidate_read_len=candidate_read_len,
            overlap_len=overlap_len,
            new_tail_len=new_tail_len,
            new_ref_len=new_ref_len,
            strand=row["strand"],
            identity=row["identity"],
            read_id=row["read_id"],
            ref_start=row["ref_start"],
            ref_end=row["ref_end"],
        )
    finally:
        await db.close()


# ── BAM Cache ─────────────────────────────────────────────────────────

from bam_cache import get_cache


async def _preload_bam_asset(db, asset_id: str):
    """Pre-load a BAM/BAI/FASTA file into the memory cache."""
    file_path = await _resolve_asset(db, asset_id)
    if file_path:
        cache = get_cache()
        cache.preload(file_path, asset_id)


@app.get("/api/cache/stats")
async def cache_stats():
    """Return BAM cache statistics."""
    return get_cache().get_stats()


@app.post("/api/cache/preload")
async def cache_preload(project_id: int = Query(1), path_id: str = Query(...), round_no: int = Query(...)):
    """Pre-load BAM/BAI for a specific round into the memory cache."""
    db = await get_db()
    try:
        cursor = await db.execute(
            "SELECT bam, bai, ref_fa FROM rounds WHERE path_id = ? AND round_no = ?",
            (path_id, round_no),
        )
        row = await cursor.fetchone()
        if not row:
            raise HTTPException(404, f"Round {round_no} not found for {path_id}")

        results = {}
        for key in ("bam", "bai", "ref_fa"):
            if row[key]:
                await _preload_bam_asset(db, row[key])
                results[key] = "preloaded"
        return {"status": "ok", "round": f"{path_id}/round_{round_no}", **results}
    finally:
        await db.close()


# ── Asset Serving ────────────────────────────────────────────────────

async def _resolve_asset(db, asset_id: str) -> str | None:
    """Resolve an asset_id to an absolute file path."""
    cursor = await db.execute(
        "SELECT file_path FROM assets WHERE asset_id = ?",
        (asset_id,),
    )
    row = await cursor.fetchone()
    return row["file_path"] if row else None


@app.get("/api/assets/{asset_id:path}")
async def get_asset(asset_id: str, request: Request):
    """Serve asset files with HTTP Range support. BAM/BAI served from memory cache when available."""
    db = await get_db()
    try:
        file_path = await _resolve_asset(db, asset_id)
        if not file_path:
            raise HTTPException(404, f"Asset not found: {asset_id}")
        # Pass asset_id for cache lookup in stream_asset
        return await stream_asset(file_path, asset_id, request)
    finally:
        await db.close()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8765, log_level="info")
