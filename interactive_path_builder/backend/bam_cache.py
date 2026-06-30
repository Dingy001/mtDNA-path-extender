"""In-memory BAM/BAI file cache for fast IGV.js serving.

Stores BAM and BAI files in memory with LRU eviction.
IGV.js makes many small HTTP Range requests; serving from RAM
is orders of magnitude faster than reading from disk each time.
"""

from __future__ import annotations

import os
import time
from collections import OrderedDict
from typing import Optional


class BamCache:
    """LRU cache for BAM/BAI files with byte-level access."""

    def __init__(self, max_size_bytes: int = 500 * 1024 * 1024):
        self._max_size = max_size_bytes
        self._size = 0
        # asset_id -> (data: bytes, mtime: float, access_count: int)
        self._cache: OrderedDict[str, tuple[bytes, float, int]] = OrderedDict()
        self._hits = 0
        self._misses = 0
        self._preloaded = 0

    # ── Stats ────────────────────────────────────────────────────────

    @property
    def size(self) -> int:
        return self._size

    @property
    def max_size(self) -> int:
        return self._max_size

    @property
    def usage_pct(self) -> float:
        return round(self._size / self._max_size * 100, 1)

    @property
    def entries(self) -> int:
        return len(self._cache)

    @property
    def hits(self) -> int:
        return self._hits

    @property
    def misses(self) -> int:
        return self._misses

    @property
    def preloaded(self) -> int:
        return self._preloaded

    # ── Core operations ──────────────────────────────────────────────

    def get(self, asset_id: str) -> Optional[bytes]:
        """Get cached data for an asset_id. Returns None on miss."""
        entry = self._cache.get(asset_id)
        if entry is None:
            self._misses += 1
            return None
        # Move to end (most recently used)
        self._cache.move_to_end(asset_id)
        data, mtime, count = entry
        self._cache[asset_id] = (data, mtime, count + 1)
        self._hits += 1
        return data

    def put(self, asset_id: str, data: bytes):
        """Store data in cache, evicting old entries if needed."""
        # If already cached, update
        if asset_id in self._cache:
            old_data, _, _ = self._cache[asset_id]
            self._size -= len(old_data)
            del self._cache[asset_id]

        data_size = len(data)

        # Evict until we have enough space
        while self._size + data_size > self._max_size and self._cache:
            evict_id, (evict_data, _, _) = self._cache.popitem(last=False)
            self._size -= len(evict_data)

        # If still too large (single file bigger than max), don't cache
        if data_size > self._max_size:
            return

        self._cache[asset_id] = (data, time.time(), 0)
        self._size += data_size

    def preload(self, file_path: str, asset_id: str) -> bool:
        """Read a file from disk and store in cache. Returns True on success."""
        if os.path.isfile(file_path):
            try:
                with open(file_path, "rb") as f:
                    data = f.read()
                self.put(asset_id, data)
                self._preloaded += 1
                return True
            except OSError:
                pass
        return False

    def preload_bam_pair(self, bam_path: str, bai_path: str,
                         bam_asset_id: str, bai_asset_id: str) -> dict:
        """Pre-load both BAM and BAI files. Returns status dict."""
        result = {"bam": False, "bai": False}
        if self.preload(bam_path, bam_asset_id):
            result["bam"] = True
        if self.preload(bai_path, bai_asset_id):
            result["bai"] = True
        return result

    def clear(self):
        """Clear all cached data."""
        self._cache.clear()
        self._size = 0
        self._hits = 0
        self._misses = 0

    def get_stats(self) -> dict:
        """Return cache statistics."""
        total = self._hits + self._misses
        hit_rate = round(self._hits / total * 100, 1) if total > 0 else 0.0
        return {
            "entries": self.entries,
            "size_mb": round(self._size / (1024 * 1024), 1),
            "max_mb": round(self._max_size / (1024 * 1024), 1),
            "usage_pct": self.usage_pct,
            "hits": self._hits,
            "misses": self._misses,
            "hit_rate_pct": hit_rate,
            "preloaded": self._preloaded,
        }


# Global singleton
_cache = BamCache()


def get_cache() -> BamCache:
    return _cache
