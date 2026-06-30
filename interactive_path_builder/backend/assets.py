"""Asset file serving with HTTP Range support for IGV.js.
Uses aiofiles for async I/O + BamCache for full-file in-memory caching.
"""

from __future__ import annotations

import os
import re
from typing import AsyncGenerator

import aiofiles
from fastapi import HTTPException, Request
from fastapi.responses import StreamingResponse

from bam_cache import get_cache


CHUNK_SIZE = 65536  # 64KB chunks for streaming


async def _file_range_generator(file_path: str, start: int, end: int) -> AsyncGenerator[bytes, None]:
    """Yield byte range [start, end] from a file using async I/O."""
    remaining = end - start + 1
    async with aiofiles.open(file_path, "rb") as f:
        await f.seek(start)
        while remaining > 0:
            chunk_size = min(CHUNK_SIZE, remaining)
            chunk = await f.read(chunk_size)
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


_RANGE_RE = re.compile(r"bytes=(\d+)-(\d*)")


def _parse_range(range_header: str, file_size: int) -> tuple[int, int]:
    """Parse HTTP Range header into (start, end) inclusive."""
    m = _RANGE_RE.match(range_header)
    if not m:
        raise ValueError(f"Invalid Range header: {range_header}")
    start = int(m.group(1))
    end_str = m.group(2)
    if end_str:
        end = int(end_str)
    else:
        end = file_size - 1
    if start >= file_size or end >= file_size or start > end:
        raise ValueError(f"Invalid range: {start}-{end} for file size {file_size}")
    return start, end


async def _read_range_from_file(file_path: str, start: int, end: int) -> bytes:
    """Read a byte range from a file as bytes."""
    size = end - start + 1
    async with aiofiles.open(file_path, "rb") as f:
        await f.seek(start)
        return await f.read(size)


def _is_bam_or_bai(asset_id: str) -> bool:
    """Check if an asset_id refers to a BAM or BAI file."""
    aid = asset_id.lower()
    return aid.endswith(".bam") or aid.endswith(".bam.bai") or aid.endswith(".bai")


async def stream_asset(file_path: str, asset_id: str, request: Request) -> StreamingResponse:
    """
    Return a StreamingResponse for a file, supporting HTTP Range (206 Partial Content).
    For BAM/BAI files, checks the in-memory BamCache first.
    """
    if not os.path.isfile(file_path):
        raise HTTPException(status_code=404, detail="Asset not found")

    file_size = os.path.getsize(file_path)
    range_header = request.headers.get("range")

    cache = get_cache()

    if range_header:
        try:
            start, end = _parse_range(range_header, file_size)
        except ValueError:
            raise HTTPException(status_code=416, detail="Range Not Satisfiable")

        content_length = end - start + 1
        headers = {
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Content-Length": str(content_length),
            "Accept-Ranges": "bytes",
            "Cache-Control": "public, max-age=3600",
        }

        # For BAM/BAI files: serve from pre-loaded cache when available
        if _is_bam_or_bai(asset_id):
            cached_data = cache.get(asset_id)
            if cached_data is not None:
                # Slice the requested range from cached full-file data
                chunk = cached_data[start:end + 1]
                return StreamingResponse(
                    iter([chunk]),
                    status_code=206,
                    media_type="application/octet-stream",
                    headers=headers,
                )

        # Fallback: stream from disk
        return StreamingResponse(
            _file_range_generator(file_path, start, end),
            status_code=206,
            media_type="application/octet-stream",
            headers=headers,
        )

    # No Range header → send whole file (for FASTA, TSV etc.)
    return StreamingResponse(
        _file_range_generator(file_path, 0, file_size - 1),
        status_code=200,
        media_type="application/octet-stream",
        headers={
            "Content-Length": str(file_size),
            "Accept-Ranges": "bytes",
            "Cache-Control": "public, max-age=3600",
        },
    )
