"""SQLite database setup and helpers."""

from __future__ import annotations

import aiosqlite
import os
from typing import Optional

DB_PATH = os.path.join(os.path.dirname(__file__), "interactive_path_builder.db")


async def get_db() -> aiosqlite.Connection:
    """Get a database connection with WAL mode enabled."""
    db = await aiosqlite.connect(DB_PATH)
    db.row_factory = aiosqlite.Row
    await db.execute("PRAGMA journal_mode=WAL;")
    await db.execute("PRAGMA busy_timeout=5000;")
    await db.execute("PRAGMA foreign_keys=ON;")
    return db


async def init_db():
    """Create tables if they don't exist."""
    db = await get_db()
    try:
        await db.executescript("""
            CREATE TABLE IF NOT EXISTS projects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                root_path TEXT NOT NULL,
                fastq_path TEXT DEFAULT '',
                created_at TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS paths (
                path_id TEXT PRIMARY KEY,
                project_id INTEGER NOT NULL,
                parent_path_id TEXT,
                split_round INTEGER,
                split_candidate TEXT,
                split_mode TEXT,
                split_clip_site TEXT,
                split_rep_read TEXT,
                start_round INTEGER DEFAULT 0,
                current_round INTEGER DEFAULT 0,
                status TEXT DEFAULT 'ACTIVE',
                current_ref TEXT,
                final_ref_len INTEGER,
                end_round INTEGER,
                num_rounds INTEGER,
                FOREIGN KEY (project_id) REFERENCES projects(id)
            );

            CREATE TABLE IF NOT EXISTS rounds (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                path_id TEXT NOT NULL,
                round_no INTEGER NOT NULL,
                ref_fa TEXT,
                ref_fai TEXT,
                bam TEXT,
                bai TEXT,
                has_candidates INTEGER DEFAULT 0,
                has_clip_summary INTEGER DEFAULT 0,
                accepted_candidate TEXT,
                accepted_mode TEXT,
                accepted_rep_read TEXT,
                FOREIGN KEY (path_id) REFERENCES paths(path_id)
            );

            CREATE TABLE IF NOT EXISTS candidates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                round_id INTEGER NOT NULL,
                read_id TEXT NOT NULL,
                strand TEXT DEFAULT '+',
                read_len INTEGER DEFAULT 0,
                read_start INTEGER DEFAULT 0,
                read_end INTEGER DEFAULT 0,
                ref_start INTEGER DEFAULT 0,
                ref_end INTEGER DEFAULT 0,
                nmatch INTEGER DEFAULT 0,
                aln_len INTEGER DEFAULT 0,
                mapq INTEGER DEFAULT 0,
                identity REAL DEFAULT 0.0,
                ref_suffix INTEGER DEFAULT 0,
                read_prefix INTEGER DEFAULT 0,
                tail_len INTEGER DEFAULT 0,
                score REAL DEFAULT 0.0,
                is_accepted INTEGER DEFAULT 0,
                candidate_mode TEXT,
                FOREIGN KEY (round_id) REFERENCES rounds(id)
            );

            CREATE TABLE IF NOT EXISTS candidate_selections (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                round_id INTEGER NOT NULL,
                candidate_id TEXT,
                mode TEXT,
                source_clip_site TEXT,
                rep_read TEXT,
                tail_len INTEGER,
                ref_len INTEGER,
                strict_reads INTEGER,
                no_clip_reads INTEGER,
                clip_reads INTEGER,
                no_clip_ratio REAL,
                clip_ratio REAL,
                status TEXT,
                FOREIGN KEY (round_id) REFERENCES rounds(id)
            );

            CREATE TABLE IF NOT EXISTS clip_summaries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                round_id INTEGER NOT NULL,
                metric TEXT NOT NULL,
                count INTEGER,
                ratio REAL,
                FOREIGN KEY (round_id) REFERENCES rounds(id)
            );

            CREATE TABLE IF NOT EXISTS operations (
                operation_id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT DEFAULT (datetime('now')),
                path_id TEXT NOT NULL,
                round_no INTEGER,
                action TEXT,
                note TEXT,
                FOREIGN KEY (path_id) REFERENCES paths(path_id)
            );

            CREATE TABLE IF NOT EXISTS assets (
                asset_id TEXT PRIMARY KEY,
                file_path TEXT NOT NULL,
                file_size INTEGER DEFAULT 0,
                mime_type TEXT DEFAULT 'application/octet-stream'
            );
        """)
        await db.commit()
    finally:
        await db.close()
