"""Interactive mtDNA path extension engine.
Runs minimap2, scores candidates, stitches selected reads.
"""

from __future__ import annotations

import asyncio
import csv
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

# ── Configuration ─────────────────────────────────────────────────────

MINIMAP2 = os.path.expanduser("~/.local/bin/minimap2")
SEQTK = os.path.expanduser("~/.local/bin/seqtk")
THREADS = 10
MAX_TARGET_READS = 50000     # cap on reads to map (for speed)
MAX_SUFFIX = 200
MAX_PREFIX = 200


def _run_sync(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    """Run a command synchronously, return CompletedProcess.
    Defaults to capture_output=True if no stdout/stderr is provided.
    """
    if 'stdout' not in kwargs and 'stderr' not in kwargs:
        kwargs.setdefault('capture_output', True)
    kwargs.setdefault('text', True)
    return subprocess.run(cmd, **kwargs)


async def _run_async(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    """Run a command asynchronously."""
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        **kwargs,
    )
    stdout, stderr = await proc.communicate()
    return subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)


# ── Seed initialization ──────────────────────────────────────────────

def init_seed_ref(fastq_path: str, seed_read_id: str, output_dir: str) -> str:
    """Extract the seed read from FASTQ and write as the initial ref.fa.
    Returns the path to ref.fa.
    """
    os.makedirs(output_dir, exist_ok=True)
    ref_path = os.path.join(output_dir, "ref.fa")

    # Use seqtk to extract the seed read
    read_list_path = os.path.join(output_dir, "seed_read.txt")
    with open(read_list_path, "w") as f:
        f.write(f"{seed_read_id}\n")

    cmd = [SEQTK, "subseq", fastq_path, read_list_path]
    result = _run_sync(cmd)

    if result.returncode != 0:
        raise RuntimeError(f"seqtk failed: {result.stderr}")

    # Convert FASTQ to FASTA (seqtk subseq outputs FASTQ; we need FASTA)
    with open(ref_path, "w") as f:
        # Parse FASTQ output, write as FASTA
        lines = result.stdout.strip().split("\n")
        if len(lines) >= 4:
            # Read name line (FASTQ @ → FASTA >)
            f.write(f">{seed_read_id}\n")
            # Sequence line
            f.write(f"{lines[1]}\n")
        else:
            raise RuntimeError(f"seqtk output too short for seed {seed_read_id}")

    # Index the reference (using pysam)
    import pysam
    try:
        pysam.FastaFile(ref_path)
    except Exception:
        pass  # faidx generation handled by pysam automatically

    return ref_path


# ── PAF parsing ──────────────────────────────────────────────────────

class RankRow:
    """One candidate read alignment row.

    Supports two formats:
    - PAF format (12 cols): read_id, read_len, read_start, read_end, strand,
      ref_name, ref_len, ref_start, ref_end, nmatch, aln_len, mapq
    - Pipeline TSV format (16 cols): read_id, strand, read_len, read_start,
      read_end, ref_name, ref_len, ref_start, ref_end, nmatch, aln_len,
      mapq, identity, ref_suffix, read_prefix, tail_len
    """
    def __init__(self, parts: list[str]):
        n = len(parts)
        if n >= 12:
            # PAF format (standard minimap2 output)
            self.read_id = parts[0]
            self.read_len = int(parts[1])
            self.read_start = int(parts[2])
            self.read_end = int(parts[3])
            self.strand = parts[4]
            self.ref_name = parts[5]
            self.ref_len = int(parts[6])
            self.ref_start = int(parts[7])
            self.ref_end = int(parts[8])
            self.nmatch = int(parts[9])
            self.aln_len = int(parts[10])
            self.mapq = int(parts[11])

            # Calculate derived fields
            self.identity = self.nmatch / self.aln_len if self.aln_len > 0 else 0.0
            self.ref_suffix = self.ref_len - self.ref_end
            self.read_prefix = self.read_start
            self.tail_len = self.read_len - self.read_end

            # Parse optional PAF tags (NM, MD, etc.)
            if n > 12:
                self._parse_tags(parts[12:])
        elif n >= 16:
            # Pipeline TSV format
            self.read_id = parts[0]
            self.strand = parts[1]
            self.read_len = int(parts[2])
            self.read_start = int(parts[3])
            self.read_end = int(parts[4])
            self.ref_name = parts[5]
            self.ref_len = int(parts[6])
            self.ref_start = int(parts[7])
            self.ref_end = int(parts[8])
            self.nmatch = int(parts[9])
            self.aln_len = int(parts[10])
            self.mapq = int(parts[11])
            self.identity = float(parts[12])
            self.ref_suffix = int(parts[13])
            self.read_prefix = int(parts[14])
            self.tail_len = int(parts[15])
        else:
            raise ValueError(f"Expected >=12 columns, got {n}")

    def _parse_tags(self, tags: list[str]):
        """Parse optional PAF tags (NM, AS, etc.)."""
        for tag in tags:
            if tag.startswith("NM:i:"):
                try:
                    nm = int(tag.split(":")[2])
                    if self.aln_len > 0:
                        self.identity = 1.0 - nm / self.aln_len
                except (ValueError, IndexError):
                    pass

    def to_tsv(self) -> str:
        # Pipeline TSV format: read_id, strand, read_len, ...
        return "\t".join(str(getattr(self, f)) for f in [
            "read_id", "strand", "read_len", "read_start", "read_end",
            "ref_name", "ref_len", "ref_start", "ref_end", "nmatch",
            "aln_len", "mapq", "identity", "ref_suffix", "read_prefix",
            "tail_len",
        ])

    def compute_score(self) -> float:
        """Score = identity*5000 + min(aln_len,10000) + min(tail_len,10000)
                  - min(ref_suffix,10000) - min(read_prefix,10000)
                  + no_clip_reads*100 - clip_reads*20
           Note: no_clip_reads and clip_reads are not in PAF alone;
                 default to 0 for first-pass scoring.
        """
        score = (
            self.identity * 5000
            + min(self.aln_len, 10000)
            + min(self.tail_len, 10000)
            - min(self.ref_suffix, 10000)
            - min(self.read_prefix, 10000)
        )
        return round(score, 2)


def parse_paf(paf_path: str, max_suffix: int = MAX_SUFFIX) -> list[RankRow]:
    """Parse a PAF file into RankRow objects, filter by suffix/prefix."""
    rows = []
    read_scores = {}  # read_id -> best score (keep best alignment per read)
    with open(paf_path) as f:
        for line in f:
            parts = line.strip().split("\t")
            if len(parts) < 12:
                continue

            row = RankRow(parts)

            # Filter by suffix/prefix
            if row.ref_suffix > max_suffix or row.read_prefix > MAX_PREFIX:
                continue

            score = row.compute_score()
            if row.read_id not in read_scores or score > read_scores[row.read_id][0]:
                read_scores[row.read_id] = (score, row)

    return [entry[1] for entry in sorted(
        read_scores.values(), key=lambda x: x[0], reverse=True
    )]


# ── Mapping ──────────────────────────────────────────────────────────

def run_minimap2(ref_fa: str, reads_fastq: str, output_paf: str,
                 reads_list: Optional[str] = None) -> str:
    """Run minimap2 to map reads against the reference.

    If reads_list is provided, first extract those reads from the FASTQ.
    Returns the path to the output PAF file.
    """
    fastq_to_map = reads_fastq

    if reads_list:
        # Extract only the specified reads from the FASTQ
        subset_fastq = output_paf.replace(".paf", ".subset.fastq")
        cmd = [SEQTK, "subseq", reads_fastq, reads_list]
        with open(subset_fastq, "w") as f:
            result = _run_sync(cmd, stdout=f)
        if result.returncode != 0:
            raise RuntimeError(f"seqtk subseq failed: {result.stderr}")
        fastq_to_map = subset_fastq

    cmd = [
        MINIMAP2, "-t", str(THREADS), "-x", "map-hifi",
        ref_fa, fastq_to_map,
    ]
    with open(output_paf, "w") as f:
        result = _run_sync(cmd, stdout=f)

    if result.returncode != 0:
        raise RuntimeError(f"minimap2 failed: {result.stderr}")

    return output_paf


def generate_candidate_table(ranked_rows: list[RankRow],
                             output_dir: str) -> str:
    """Write the extension_rank.strict_3prime.tsv and candidate_selection.tsv."""
    os.makedirs(output_dir, exist_ok=True)

    # Write extension_rank.strict_3prime.tsv
    rank_path = os.path.join(output_dir, "extension_rank.strict_3prime.tsv")
    with open(rank_path, "w") as f:
        header = [
            "read_id", "strand", "read_len", "read_start", "read_end",
            "ref_name", "ref_len", "ref_start", "ref_end", "nmatch",
            "aln_len", "mapq", "identity", "ref_suffix", "read_prefix",
            "tail_len",
        ]
        f.write("\t".join(header) + "\n")
        for row in ranked_rows:
            f.write(row.to_tsv() + "\n")

    # Write candidate_selection.tsv (top candidate as default)
    cs_path = os.path.join(output_dir, "candidate_selection.tsv")
    with open(cs_path, "w") as f:
        f.write("\t".join([
            "candidate_id", "mode", "source_clip_site", "rep_read",
            "tail_len", "ref_len", "strict_reads",
            "no_clip_reads", "clip_reads",
            "no_clip_ratio", "clip_ratio",
            "internal_clip_sites", "status", "spawned_path",
        ]) + "\n")
        if ranked_rows:
            best = ranked_rows[0]
            f.write("\t".join([
                "normal", "normal", "NA",
                best.read_id, str(best.tail_len), str(best.ref_len),
                "0", "0", "0", "0", "0", "0",
                "CANDIDATE", "NA",
            ]) + "\n")

    return rank_path


# ── Stitching ────────────────────────────────────────────────────────

def stitch_read(ref_fa: str, read_fastq: str, read_id: str,
                ref_start: int, ref_end: int, tail_len: int,
                output_dir: str) -> str:
    """Stitch a selected read to the reference to create a new ref.fa.

    The stitch works as follows:
    1. Read the reference sequence
    2. Read the candidate read's sequence
    3. Find the overlap region
    4. Concatenate: ref[0:overlap_end] + read[overlap_end:]

    Returns the path to the new ref.fa.
    """
    os.makedirs(output_dir, exist_ok=True)
    new_ref_path = os.path.join(output_dir, "ref.fa")

    # Extract the specific read from FASTQ
    read_list_path = os.path.join(output_dir, "selected_read.txt")
    with open(read_list_path, "w") as f:
        f.write(f"{read_id}\n")

    cmd = [SEQTK, "subseq", read_fastq, read_list_path]
    result = subprocess.run(cmd, capture_output=True, text=True)

    if result.returncode != 0:
        raise RuntimeError(f"Failed to extract read {read_id}: {result.stderr}")

    # Parse read sequence from FASTQ output (don't write .fa file)
    read_seq = ""
    lines = result.stdout.strip().split("\n")
    for line in lines:
        if not line.startswith("@") and not line.startswith("+"):
            # Skip quality lines (after + line)
            read_seq = line.strip()
            break
    # If FASTQ has multi-line sequence, get all seq lines
    in_seq = False
    in_qual = False
    seq_parts = []
    for line in lines:
        if line.startswith("@") and not in_seq:
            in_seq = True
            continue
        if in_seq and line.startswith("+"):
            in_seq = False
            in_qual = True
            continue
        if in_seq:
            seq_parts.append(line.strip())
        if in_qual:
            break  # skip quality
    if seq_parts:
        read_seq = "".join(seq_parts)

    # Read the reference sequence
    ref_seq = ""
    with open(ref_fa) as f:
        f.readline()  # skip header
        ref_seq = "".join(line.strip() for line in f)

    # Stitch: ref[0:overlap_start] + read[0:read_len]
    # The overlap region is ref[ref_start:ref_end]
    overlap_start = ref_start
    new_seq = ref_seq[:overlap_start] + read_seq

    # Write new reference
    new_ref_name = f"{Path(ref_fa).stem}_extended_with_{read_id}"
    with open(new_ref_path, "w") as f:
        f.write(f">{new_ref_name}\n")
        # Write 80 bp per line
        for i in range(0, len(new_seq), 80):
            f.write(new_seq[i:i+80] + "\n")

    # Index the new reference (using pysam)
    import pysam
    pysam.FastaFile(new_ref_path)

    stats = {
        "ref_len": len(ref_seq),
        "read_len": len(read_seq),
        "overlap_len": ref_end - ref_start,
        "tail_len": tail_len,
        "new_ref_len": len(new_seq),
    }
    return new_ref_path, stats


# ── Async wrappers for API ───────────────────────────────────────────

async def run_extension_async(ref_fa: str, fastq_path: str,
                               output_dir: str,
                               reads_list_path: Optional[str] = None) -> dict:
    """Async pipeline: mapping → scoring → candidate table.
    Returns summary dict.
    """
    paf_path = os.path.join(output_dir, "reads_vs_ref.paf")

    # Step 1: mapping
    await _run_async([
        MINIMAP2, "-t", str(THREADS), "-x", "map-hifi",
        ref_fa, fastq_path,
    ])
    # Re-run with file output
    cmd = [MINIMAP2, "-t", str(THREADS), "-x", "map-hifi", ref_fa, fastq_path]
    with open(paf_path, "w") as f:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=f, stderr=subprocess.PIPE,
        )
        _, stderr = await proc.communicate()

    if proc.returncode != 0:
        raise RuntimeError(f"minimap2 failed: {stderr.decode()}")

    # Step 2: parse PAF
    rows = parse_paf(paf_path)

    # Step 3: write candidate files
    generate_candidate_table(rows, output_dir)

    # Step 4: return top candidates
    candidates = [
        {
            "read_id": r.read_id,
            "strand": r.strand,
            "read_len": r.read_len,
            "aln_len": r.aln_len,
            "mapq": r.mapq,
            "identity": r.identity,
            "ref_suffix": r.ref_suffix,
            "read_prefix": r.read_prefix,
            "tail_len": r.tail_len,
            "score": r.compute_score(),
            "ref_start": r.ref_start,
            "ref_end": r.ref_end,
        }
        for r in rows[:100]  # top 100
    ]

    return {
        "candidates": candidates,
        "total_candidates": len(rows),
        "paf_path": paf_path,
    }


# ── SAM-based parsing + BAM generation (Demo B enhanced) ──────────────

def parse_sam_with_pysam(sam_path: str, ref_fa: str,
                         max_suffix: int = MAX_SUFFIX,
                         max_prefix: int = MAX_PREFIX) -> tuple[list[str], list[dict]]:
    """Parse a SAM file with pysam, returning all mapped reads and extension candidates.

    Returns:
        all_mapped: list of unique read IDs that aligned to the reference
        extension_candidates: list of dicts (scored, ranked, suffix/prefix filtered)
    """
    import pysam

    # Read reference length from FASTA index
    ref_len = 0
    try:
        fa = pysam.FastaFile(ref_fa)
        ref_len = fa.lengths[0] if fa.lengths else 0
        fa.close()
    except Exception:
        pass

    samfile = pysam.AlignmentFile(sam_path, "r")
    all_mapped_set: set[str] = set()
    read_best: dict[str, dict] = {}  # read_id → best alignment by score

    for read in samfile.fetch():
        if read.is_unmapped:
            continue

        read_id = read.query_name
        read_len = read.query_length or 0
        read_start = read.query_alignment_start  # 0-based
        read_end = read.query_alignment_end       # 0-based
        ref_start = read.reference_start          # 0-based
        ref_end = read.reference_end              # 0-based
        mapq = read.mapping_quality
        aln_len = read.query_alignment_length or 0

        # Strand
        strand = "-" if read.is_reverse else "+"

        # Identity: from NM tag (edit distance)
        nm = 0
        try:
            nm = read.get_tag("NM")
        except KeyError:
            pass
        identity = 1.0 - nm / aln_len if aln_len > 0 else 0.0

        # Derived fields
        ref_suffix = ref_len - ref_end if ref_len > 0 else 0
        read_prefix = read_start
        tail_len = read_len - read_end if read_len > 0 else 0

        # Record all mapped reads
        all_mapped_set.add(read_id)

        # Filter for extension candidates
        if ref_suffix > max_suffix or read_prefix > max_prefix:
            continue

        # Score
        score = (
            identity * 5000
            + min(aln_len, 10000)
            + min(tail_len, 10000)
            - min(ref_suffix, 10000)
            - min(read_prefix, 10000)
        )
        score = round(score, 2)

        # Keep best alignment per read
        if read_id not in read_best or score > read_best[read_id]["score"]:
            read_best[read_id] = {
                "read_id": read_id,
                "strand": strand,
                "read_len": read_len,
                "read_start": read_start,
                "read_end": read_end,
                "ref_start": ref_start,
                "ref_end": ref_end,
                "nmatch": aln_len - nm,
                "aln_len": aln_len,
                "mapq": mapq,
                "identity": round(identity, 4),
                "ref_suffix": ref_suffix,
                "read_prefix": read_prefix,
                "tail_len": tail_len,
                "score": score,
            }

    samfile.close()

    # Sort extension candidates by score descending
    candidates = sorted(read_best.values(), key=lambda x: x["score"], reverse=True)

    return list(all_mapped_set), candidates


def sam_to_sorted_bam(sam_path: str, output_dir: str,
                      filter_mapped: bool = True) -> tuple[str, str]:
    """Convert a SAM file to sorted BAM + index using pysam.

    If filter_mapped=True, unmapped reads are excluded to keep BAM compact.
    Returns:
        (bam_path, bai_path)
    """
    import pysam

    os.makedirs(output_dir, exist_ok=True)
    bam_path = os.path.join(output_dir, "sorted.bam")

    sort_input = sam_path

    if filter_mapped:
        # Filter out unmapped reads → much smaller intermediate file
        filtered_sam = os.path.join(output_dir, "reads_vs_ref.filtered.sam")
        mapped_count = 0
        with pysam.AlignmentFile(sam_path, "r") as infile:
            with pysam.AlignmentFile(filtered_sam, "w", header=infile.header) as outfile:
                for read in infile.fetch():
                    if not read.is_unmapped:
                        outfile.write(read)
                        mapped_count += 1
        sort_input = filtered_sam

    # Sort → BAM
    pysam.sort("-o", bam_path, sort_input)

    # Clean up intermediate filtered SAM
    if filter_mapped and os.path.isfile(filtered_sam):
        os.remove(filtered_sam)

    # Index BAM
    pysam.index(bam_path)
    bai_path = bam_path + ".bai"

    return bam_path, bai_path
