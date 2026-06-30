# auto_multipath_forward.py 逻辑梳理

来源文件：`180:/share/home/yding25/mtDNA/MH63_auto/auto_multipath_forward.py`

该脚本实现的是一个从单条 seed read 出发的 mtDNA 3' 端迭代延伸流程。核心思想是：每一轮用当前路径的参考序列作为 base ref，从尚未解释的 reads 里找能严格贴到参考 3' 端、且自身还有 3' 尾巴的 reads，选择一个代表 read 把尾巴拼到参考后面；如果拼接后的候选参考在新延伸区域出现高支持的内部 clip 位点，就把这些 clip 位点作为分支来源，构建多条候选路径。

脚本既支持半自动单轮模式，也支持自动跑多轮、多路径分支遍历。

## 1. 全局配置

主要输入和运行参数：

- `WORKDIR = /share/home/yding25/mtDNA/MH63_auto`
- `FASTQ = WORKDIR / TIPPO.mt.fastq.gz`
- `SEED = SRR10238608.1034708`
- `RESUME_FROM_ROUND = 0`
- `OUTROOT = auto_multipath_clip_extension_from_seed_5`
- `MAX_ROUNDS = 50`
- `THREADS = 10`

3' 严格贴边筛选条件：

- `MAX_SUFFIX = 200`：read 比对到参考后，参考右端剩余长度不超过 200 bp。
- `MAX_PREFIX = 200`：read 的前缀未比对长度不超过 200 bp。

候选代表 read 的 rescue 梯度：

- 先按不同 `min_aln`、`min_tail` 和 identity cutoff 找候选。
- 从严格到宽松逐级尝试：
  - `tier1_strict`: aln >= 5000, tail >= 3000
  - `tier2_tail2000`: aln >= 5000, tail >= 2000
  - `tier3_tail1000`: aln >= 5000, tail >= 1000
  - `tier4_aln4000_tail1000`: aln >= 4000, tail >= 1000
  - `tier5_aln3000_tail1000`: aln >= 3000, tail >= 1000
- 每个 tier 内 identity 依次尝试 `0.98, 0.95, 0.90, 0.85, 0.80`。

clip 和分支相关阈值：

- `CLIP_SITE_WINDOW = 100`：clip site 聚类窗口。
- `CLIP_SITE_MIN_SUPPORT = 10`：一个 clip site 至少 10 条不同 reads 支持。
- `TERMINAL_END_WINDOW = 1000`：距离参考 3' 端 1000 bp 内的 clip 视为 terminal clip，不作为内部分支。
- `MIN_CLIP = 300`：识别分支 clip 时要求 soft/hard clip 至少 300 bp。
- `INTERNAL_CLIP_MIN_FOR_BAM = 100`：统计 no-clip/internal-clip read list 时，clip 长度至少 100 bp 才参与分类。
- `MIN_ALN = 1000`：clip site 检测时 read 比对 query bases 至少 1000。
- `CANDIDATE_MIN_STRICT_MAP_SUPPORT = 10`：候选 ref 被保留为子路径时，至少要有 10 条 strict reads 能回贴。
- `FINAL_MIN_NOCLIP_SUPPORT = 20`：候选作为最终推进路径时，no-clip reads 至少 20。
- `MAX_ACTIVE_PATHS = 200`：自动模式中最多同时维护 200 条 active path。

默认半自动策略：

- `MANUAL_SPAWN_CHILDREN = False`
- 如果发现分支 clip site，默认只构建候选并停止等待人工检查。
- 加 `--spawn-children`、`--prepare-next-paths` 或 `--auto-run` 时才自动生成子路径。

## 2. 基础工具函数

脚本通过 `run()` 和 `run_capture()` 调用外部命令，固定使用 `/bin/bash`。

依赖的外部工具：

- `seqtk`
- `minimap2`
- `samtools`
- `awk`
- `sort`
- `grep`

几个重要工具函数：

- `seqtk_subseq()`：按 read id 从 FASTQ 中抽 reads，可输出 gzip。
- `stream_ids_to_paf()`：把指定 reads 直接从 FASTQ 流式传给 minimap2，输出 PAF，不保存中间 FASTQ。
- `stream_ids_to_sorted_bam()`：把指定 reads 流式传给 minimap2 + samtools sort，得到排序 BAM 和索引。
- `samtools_faidx()`：给 FASTA 建 `.fai` 索引。
- `extract_seed_ref_from_fastq()`：从 FASTQ 中抽出 seed read，作为 `round_00/final/ref.fa`。
- `read_first_seq_fasta()` / `write_fasta()`：读取和写入单条 FASTA。
- `rc()`：反向互补序列。

脚本特意避免生成大量中间 FASTQ、split BAM 和 cumulative BAM，以节省空间。

## 3. PAF 解析与 strict 3' reads 筛选

PAF 结果由 `paf_to_rank()` 转成 `RankRow`。

每条比对记录包含：

- read id、strand、read length、read alignment start/end
- reference name、reference length、reference alignment start/end
- match 数、alignment length、mapq、identity
- `ref_suffix`：参考右端未覆盖长度，即 `ref_len - ref_end`
- `read_prefix`：read 5' 端未比对长度，按 strand 方向计算
- `tail_len`：read 在参考 3' 端之后还剩的可延伸尾巴长度，也按 strand 方向计算

输出两个表：

- `extension_rank.with_flag.tsv`：全部 PAF 记录。
- `extension_rank.strict_3prime.tsv`：只保留 `ref_suffix <= MAX_SUFFIX` 且 `read_prefix <= MAX_PREFIX` 的严格 3' 端 reads。

这个 strict 表是后续构建 normal candidate 和 clip branch candidate 的核心来源。

## 4. 代表 read 选择逻辑

`score_by_gradient()` 用 rescue tier 选择本轮代表 read。

它先读取 `extension_rank.strict_3prime.tsv`，按配置里的 tier 顺序筛选：

1. 当前 tier 和 identity cutoff 下，筛选 `aln_len >= min_aln`、`tail_len >= min_tail`、`identity >= idcut` 的 rows。
2. 如果没有候选，继续下一个 identity cutoff 或下一个 tier。
3. 一旦找到候选，就计算 extension score 并排序。

score 公式大致是：

```text
score = min(aln_len, ALN_CAP)
      + min(tail_len, TAIL_CAP)
      + IDENTITY_WEIGHT * (identity - idcut)
      + mapq_bonus
```

其中 mapq bonus：

- mapq >= 60：+3000
- mapq >= 40：+2000
- mapq >= 20：+1000
- mapq > 0：+300
- mapq = 0：+0

排序 key 是：

```text
(score, tail_len, aln_len, identity)
```

最终选择最高分 read 作为代表 read，并写出：

- `rescue_tier_summary.tsv`
- `extension_rank.selected_level.sorted.tsv`
- `selected_rescue_tier.txt`
- `selected_min_aln.txt`
- `selected_min_tail.txt`
- `selected_identity_level.txt`

## 5. 拼接候选参考

`build_candidate()` 是构建候选 ref 的核心函数。

输入包括：

- candidate 目录和 id
- candidate mode：`normal` 或 `clip_branch`
- source clip site
- representative read
- 当前 base ref
- 已解释 reads 文件
- 当前 strict reads 文件
- 当前 PAF 和 strict rank 表

具体步骤：

1. 写入代表 read id、candidate mode、source clip site。
2. 从 FASTQ 抽出代表 read，写成 `rep_read.fa`。
3. 在当前 strict rank 表中找到该代表 read 的记录。
4. 用 `select_best_paf_for_read()` 从 PAF 中挑出最匹配该 rank row 的 PAF 行。
5. 用 `append_tail()` 将代表 read 的尾巴拼到 base ref 右端：
   - 正链：取 `readseq[qend:]`
   - 负链：取 `readseq[:qstart]` 的反向互补
6. 写出新候选 `ref.fa`，并建 `.fai`。
7. 把本轮全局 strict reads 回贴到候选 ref，生成 `strict_reads_vs_ref.bam`。
8. 调用 `compute_clip_summary_and_clean_bam()` 统计 no-clip、terminal-clip、internal-clip reads。
9. 合并 explained reads：
   - parent explained reads
   - representative read
   - candidate 上 no-clip reads
10. 合并 cumulative no-clip reads。
11. 删除不再保留的大中间文件。
12. 写出 `candidate_info.tsv` 和 `candidate_status.txt`。

重要点：候选是否支持，不是只看生成它的代表 read，而是把本轮所有 strict reads 重新 map 到候选 ref 后，看有多少 reads 能稳定支持它。

## 6. clip 分类逻辑

### 6.1 CIGAR 解析

`parse_cigar()` 解析 CIGAR，计算：

- reference consumed bases
- query aligned bases
- leading soft/hard clip
- trailing soft/hard clip

soft clip 和 hard clip 都被当作 clip。

### 6.2 terminal clip 与 internal clip

`is_ref3_terminal(site_pos, ref_len)` 判断 clip 位点是否接近参考 3' 端：

```text
ref_len - site_pos <= TERMINAL_END_WINDOW
```

如果 clip 位点在参考右端 1000 bp 内，认为是 terminal extension clip，不作为内部分支。

`has_internal_clip()` 的原则是：

- leading clip 位于 `ref_start`
- trailing clip 位于 `ref_end`
- 不按 strand 改变 clip site 的参考坐标解释
- 只有远离参考 3' terminal window 的 clip 才算 internal clip

### 6.3 strict reads 的 clip summary

`compute_clip_summary_and_clean_bam()` 对 `strict_reads_vs_ref.bam` 做 read-id 级别分类，只保留 read id 列表，不保留 split BAM：

- `all_mapped_reads.txt`
- `no_clip_reads.txt`
- `terminal_clip_reads.txt`
- `clip_reads.txt`
- `clip_summary.tsv`

分类规则：

- 如果 read 有长度 >= `INTERNAL_CLIP_MIN_FOR_BAM` 的 clip，且 clip site 不在 ref 3' terminal window，归入 `clip_reads`。
- 如果 clip site 在 ref 3' terminal window，归入 `terminal_clip_reads`。
- 如果没有上述 clip，归入 `no_clip_reads`。
- internal clip 优先级高于 terminal clip。

## 7. normal candidate 上的分支 clip site 检测

每一轮先构建 normal candidate，然后对 normal candidate 的 `strict_reads_vs_ref.bam` 运行 `classify_clip_sites()`。

这个函数识别高支持内部 clip site：

1. 遍历 BAM。
2. 跳过 unmapped、低 mapq、无 CIGAR、query alignment 太短的记录。
3. 对正链，只看 trailing soft clip。
4. 对负链，只看 leading soft clip。
5. clip 长度至少 `MIN_CLIP = 300`。
6. clip site 不能位于候选 ref 右端 terminal window。
7. 按 ref name、clip side 和坐标窗口聚类。
8. 每个 site 至少 `CLIP_SITE_MIN_SUPPORT = 10` 条不同 reads 支持。
9. site score 按支持 reads 数、clip 长度、alignment 长度和 mapq 综合计算。

这里有一个非常关键的新过滤：

```text
只保留 site_center > base_ref_len 的 clip site
```

含义是：

- `site_center <= base_ref_len`：clip 位点落在本轮延伸前已有的旧 ref 区域，认为是旧区域内部扰动，不用来开新分支。
- `site_center > base_ref_len`：clip 位点落在本轮新拼接出来的 extension tail 里，才认为是新的分支信号。

输出：

- normal candidate 内：
  - `clip_sites.raw_before_base_ref_filter.tsv`
  - `clip_sites.base_ref_filter.tsv`
  - `clip_sites.filtered.tsv`
- round 目录下：
  - `branch_clip_sites.after_base_ref_filter.tsv`

## 8. 单路径单轮处理流程

`process_path_round(pm, pid, round_no)` 是半自动和自动模式共同调用的核心函数。

### 8.1 读取上一轮 final

对路径 `pid` 的第 `round_no` 轮：

- 上一轮目录是 `round_{round_no-1}/final`
- 读取：
  - `ref.fa`
  - `explained_reads.txt`
  - `cumulative_no_clip_reads.txt`

如果上一轮 final 不存在，路径停止：

```text
STOP_MISSING_PREVIOUS_FINAL
```

### 8.2 找剩余 reads

从全局 `all_reads.txt` 中排除当前路径已解释 reads：

```bash
grep -vxFf explained_reads.txt all_reads.txt > base/remaining_reads.txt
```

如果没有剩余 reads：

```text
STOP_NO_REMAINING_READS
```

### 8.3 map 剩余 reads 到 base ref

把 remaining reads 直接从 FASTQ 流式传给 minimap2：

```text
base/reads_vs_base_ref.paf
```

然后生成：

- `base/extension_rank.with_flag.tsv`
- `base/extension_rank.strict_3prime.tsv`
- `base/strict_reads.txt`

如果 strict reads 数为 0：

```text
STOP_NO_STRICT_3PRIME
```

### 8.4 构建 normal candidate

对本轮全局 strict reads 做 rescue scoring，选出 normal representative read。

如果没有可用代表 read：

```text
STOP_NO_RESCUE_TIER_CANDIDATE
```

否则构建：

```text
round_xx/candidates/normal/
```

并把 normal candidate 的 strict reads 回贴结果拿来检测新 tail 区域的 internal clip sites。

### 8.5 如果 normal 没有分支 clip site

如果 `classify_clip_sites()` 返回空：

1. 直接把 `candidates/normal` 移动为 `round_xx/final`。
2. 更新路径 `current_round.txt`。
3. 写 `run_summary.tsv`。
4. 检查 final 的 no-clip support：
   - 如果 `no_clip_reads >= FINAL_MIN_NOCLIP_SUPPORT`，路径保持 ACTIVE。
   - 否则停止：

```text
STOP_LOW_NOCLIP_SUPPORT
```

无分支时，当前路径本身继续进入下一轮。

### 8.6 如果 normal 有分支 clip site

对每个保留下来的 clip site：

1. 调用 `extract_clip_subset()` 从 normal candidate 的 BAM 中抽取支持该 clip site 的 reads。
2. 如果 subset reads 少于 `MIN_SITE_SUPPORT_READS = 10`，该 site candidate 失败：

```text
FAIL_LOW_CLIP_SITE_SUPPORT
```

3. 将 subset reads 重新 map 到 base ref。
4. 对 subset strict reads 再跑 `score_by_gradient()`，选择该分支的代表 read。
5. 如果没有代表 read：

```text
FAIL_NO_EXTENSION_CANDIDATE
```

6. 如果代表 read 不在本轮全局 strict 表里：

```text
FAIL_REP_NOT_GLOBAL_STRICT
```

7. 否则构建该 clip branch candidate：

```text
round_xx/candidates/site_0001/
round_xx/candidates/site_0002/
...
```

所有候选写入：

- `candidate_selection.tsv`
- `manual_spawn_plan.tsv`

`manual_spawn_plan.tsv` 会标记 `pass_support`：

```text
status == BUILT
and all_mapped_strict_reads >= CANDIDATE_MIN_STRICT_MAP_SUPPORT
and no_clip_reads >= FINAL_MIN_NOCLIP_SUPPORT
```

### 8.7 半自动分支行为

默认 `MANUAL_SPAWN_CHILDREN = False`。

如果发现分支 site，脚本会：

- 写 `MANUAL_REVIEW_REQUIRED.txt`
- 标记当前路径：

```text
MANUAL_REVIEW_REQUIRED
```

- 清空 active paths。
- 不自动创建 child paths。

用户需要检查：

- `candidate_selection.tsv`
- `manual_spawn_plan.tsv`
- `branch_clip_sites.after_base_ref_filter.tsv`
- normal candidate 的 raw/filter clip site 表

然后可以用：

- `--spawn-children`：生成所有 passing candidates。
- `--prepare-next-paths`：同上。
- `--spawn-candidates normal,site_0001`：手工指定候选生成子路径。

### 8.8 自动分支行为

如果 `MANUAL_SPAWN_CHILDREN = True`，脚本自动遍历 `candidate_selection.tsv`，对满足支持阈值的候选调用 `pm.spawn_child()`。

如果生成了子路径：

```text
父路径状态 = BRANCHED
子路径状态 = ACTIVE
```

如果没有任何候选通过，且 `STOP_ON_UNRESOLVED_CLIP = True`：

```text
STOP_UNRESOLVED_CLIP
```

如果 `STOP_ON_UNRESOLVED_CLIP = False`，则 fallback 到 normal candidate 继续同一路径。

## 9. 路径管理

路径由 `PathManager` 管理。

路径编号格式：

```text
path_000001
path_000002
...
```

### 9.1 根路径

`create_root()` 创建 `path_000001`：

- 从 FASTQ 中抽 seed read。
- 写入 `round_00/final/ref.fa`。
- `explained_reads.txt` 和 `cumulative_no_clip_reads.txt` 初始都只包含 seed。
- 建 `.fai`。
- 写：
  - `path_info.tsv`
  - `status.txt`
  - `current_round.txt`
  - `run_summary.tsv`
  - `path_registry.tsv`

### 9.2 子路径

`spawn_child()` 用一个 candidate 创建新 child path：

1. 复制父路径在 split round 之前的历史 final。
2. 把 candidate 复制成 child 的 `round_{split_round}/final`。
3. 写 child 的 `path_info.tsv`、`status.txt`、`current_round.txt`、`run_summary.tsv`。
4. 追加 `path_registry.tsv`。

也就是说，分支点所在 round 的候选结果成为子路径的 final；下一轮会从这个子路径继续延伸。

## 10. 自动多轮运行

`run_auto_until_no_active()` 是全自动入口，由 `--auto-run` 启用。

它会强制：

```python
MANUAL_SPAWN_CHILDREN = True
```

自动运行逻辑：

1. 从 `active_paths.txt` 读取当前 active paths。
2. 如果没有，则根据目录结构发现符合条件的 active paths。
3. 如果从第 1 轮开始且 root 已存在，则默认使用 `path_000001`。
4. 从 `start_round` 跑到 `max_rounds`。
5. 每一轮依次处理所有 active paths。
6. 每条 path 的输出可能是：
   - `[同一个 pid]`：没有分支，路径继续。
   - `[child pids]`：发生分支，父路径停止，子路径进入下一轮。
   - `[]`：路径停止。
7. 每轮结束后合并所有输出 paths，写回 `active_paths.txt`。
8. 如果没有 active paths，自动停止。

每轮会写：

- `active_paths.round_xx.input.txt`
- `active_paths.round_xx.output.txt`
- `auto_round_xx.summary.tsv`

## 11. 命令行入口

主要参数：

- `--workdir`
- `--fastq`
- `--root`：必填，输出根目录。
- `--seed`
- `--init-root`：初始化 `path_000001/round_00/final`。
- `--path-id`：单轮模式下处理哪条路径，默认 `path_000001`。
- `--round`：处理第几轮；自动模式下是起始轮。
- `--auto-run`：自动跑所有 active paths。
- `--spawn-children`：单轮后自动生成所有 passing candidates。
- `--prepare-next-paths`：`--spawn-children` 的别名。
- `--spawn-candidates`：手动指定候选生成子路径。
- `--force-all-reads`：重建 `all_reads.txt`。
- `--threads`
- `--max-rounds`

初始化和运行顺序：

1. 设置全局 `WORKDIR`、`FASTQ`、`OUTROOT`、`SEED`、`THREADS`。
2. 创建 `OUTROOT/paths`。
3. 如需要，创建或重建 `all_reads.txt`。
4. 写配置快照 `config.semiauto.tsv`。
5. 初始化 registry/stopped 文件。
6. 根据已有路径设置 path counter。
7. 如果 `--init-root`，创建 root path。
8. 如果 `--auto-run`，进入自动多轮模式，并最终调用 `build_final_summary()`。
9. 否则运行单路径单轮模式。
10. 如指定 `--spawn-candidates`，在候选已经构建后手动生成子路径。

## 12. 最终汇总

自动模式结束后，`build_final_summary()` 会整理所有路径：

- `path_summary.tsv`
- `final_candidates/`
- `final_path/`
- `final_path/final_path_manifest.tsv`

`path_summary.tsv` 记录每条路径：

- path id
- parent path id
- end round
- status
- final ref 路径和长度
- final explained reads
- 最后一轮 no-clip / clip reads 数
- no-clip / clip ratio
- path 目录中 round 数

`final_candidates/` 会复制每条 path 的 final ref 和部分相关文件。

`final_path/` 主要复制终止状态路径的 final ref、used reads 和 BAM/BAM index。

终止状态包括：

- `STOP_NO_REMAINING_READS`
- `STOP_NO_STRICT_3PRIME`
- `STOP_NO_RESCUE_TIER_CANDIDATE`
- `STOP_LOW_NOCLIP_SUPPORT`
- `STOP_UNRESOLVED_CLIP`
- `STOP_MISSING_PREVIOUS_FINAL`

## 13. 目录结构概览

典型输出结构：

```text
OUTROOT/
  all_reads.txt
  config.semiauto.tsv
  path_registry.tsv
  stopped_paths.txt
  active_paths.txt
  active_paths.history.tsv
  active_paths.round_xx.input.txt
  active_paths.round_xx.output.txt
  auto_round_xx.summary.tsv
  path_summary.tsv
  final_candidates/
  final_path/
  paths/
    path_000001/
      path_info.tsv
      status.txt
      current_round.txt
      run_summary.tsv
      round_00/
        final/
          ref.fa
          ref.fa.fai
          explained_reads.txt
          cumulative_no_clip_reads.txt
      round_01/
        base/
          remaining_reads.txt
          reads_vs_base_ref.paf
          extension_rank.with_flag.tsv
          extension_rank.strict_3prime.tsv
          strict_reads.txt
        candidates/
          normal/
          site_0001/
          site_0002/
        final/
        candidate_selection.tsv
        manual_spawn_plan.tsv
        branch_clip_sites.after_base_ref_filter.tsv
```

## 14. 整体流程图

```text
seed read
  |
  v
path_000001 round_00/final/ref.fa
  |
  v
for each round and active path:
  |
  +-- remove explained reads from all_reads
  |
  +-- map remaining reads to current base ref
  |
  +-- keep strict 3' reads
  |
  +-- select best normal representative read
  |
  +-- append representative tail to base ref
  |
  +-- remap all strict reads to candidate ref
  |
  +-- classify no-clip / terminal-clip / internal-clip
  |
  +-- detect internal clip sites in newly appended tail
        |
        +-- no clip sites:
        |     normal candidate becomes this path's final
        |     same path remains active if no-clip support is enough
        |
        +-- clip sites found:
              build branch candidates from clip-supported reads
              write candidate_selection.tsv and manual_spawn_plan.tsv
              semi-auto: stop for review
              auto: spawn passing candidates as child paths
```

## 15. 关键实现取向

这个脚本的几个核心取向很明确：

1. 从 seed 开始，不依赖已有 round 结果。
2. 每轮只沿参考 3' 方向延伸。
3. 代表 read 通过 strict 3' 贴边和 tail 长度来选。
4. 分支不是由 no-clip reads 决定，而是先构建候选，再把本轮所有 strict reads 回贴候选 ref，用 mapped strict reads 和 no-clip support 过滤。
5. 只把“新拼接 tail 区域”的内部 clip 当成新分支信号，旧 base ref 区域的 clip 被过滤掉。
6. 默认半自动，遇到分支先停下来让人检查；自动模式才批量生成子路径。
7. 为节省空间，大量中间 FASTQ、split BAM、cumulative BAM 被有意删除或不生成。

## 16. 需要注意的细节

- 文件开头 docstring 里的运行脚本名是 `auto_multipath_clip_extension_from_seed.py`，与当前文件名 `auto_multipath_forward.py` 不一致，可能是历史遗留。
- `build_bam_from_read_ids()` 定义了但当前主流程里没有直接使用。
- `--max-rounds` 的 help 文案说“for documentation/config only”，但在 `--auto-run` 模式中实际用于控制自动运行终止轮数。
- `MIN_MAPQ = 0`，所以默认不按 mapq 过滤；mapq 主要参与代表 read 和 clip site scoring。
- `STOP_ON_UNRESOLVED_CLIP = True` 时，只要发现 clip 但没有候选通过支持阈值，该路径会停止，而不是默认沿 normal 继续。
- `active_paths.txt` 在部分停止场景会被清空；自动模式每轮结束会重新合并输出 active paths。

