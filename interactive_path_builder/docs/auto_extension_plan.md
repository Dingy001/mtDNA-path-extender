# Auto Multipath Extension — 设计方案

基于 `auto_multipath_forward.py` 的简化重设计，目标：轻量、全自动、低内存占用、目录结构简洁。

---

## 1. 目录结构

```
work_dir/
  all_reads.txt                          # FASTQ 中全部 read ID（一次性生成）

  round0/                                # 种子轮
    ref.fa                               # seed sequence
    ref.fa.fai
    summary.json                         # { ref_len, seed_read, explained: [...], remaining_count }

  round1/                                # 第一轮延伸
    mapping/
      candidates.json                    # strict 3' + rescue scored top 100
      mapped_reads.txt                   # 本轮所有比对上的 read ID
      strict_reads.txt                   # 满足 strict 3' 条件的 read ID
      _cache.json                        # 跳过重复 minimap2 的缓存
    stitch/
      ref.fa                             # 拼接后的新 ref
      ref.fa.fai
      sorted.bam                         # ★ 唯一保留的 BAM，reads 回贴到新 ref
      sorted.bam.bai
      selected.txt                       # 被选中的代表 read ID
    explained.txt                        # [rep_read] + [no_clip_support_reads]
    remaining.txt                        # 父 remaining - 本轮 explained
    summary.json                         # 本轮摘要

  round2/                                # 线性延续（无分支）
    mapping/ ...
    stitch/ ...
    ...

  round2_1/                              # 从 round2 分支出来的路径 A
    mapping/ ...
    stitch/ ...
    ...

  round2_2/                              # 从 round2 分支出来的路径 B
    mapping/ ...
    stitch/ ...
    ...

  paths/
    path1.json                           # 路径追溯
    path2.json
```

### 1.1 文件说明

| 文件 | 内容 | 目的 |
|------|------|------|
| `all_reads.txt` | FASTQ 中全部 read ID，一行一个 | 全局 read 全集 |
| `mapping/candidates.json` | top 100 候选，含 score/tail/identity 等 | 前端展示候选表 |
| `mapping/mapped_reads.txt` | 本轮所有比对上的 read ID | 统计 + stitch 步骤提取 |
| `mapping/strict_reads.txt` | 满足 strict 3' 的 read ID | clip 检测、no-clip 分类 |
| `mapping/_cache.json` | 映射结果缓存 | 避免同一轮重复跑 minimap2 |
| `stitch/ref.fa` | 拼接后新 ref | 下一轮 mapping 的参考序列 |
| `stitch/sorted.bam/bai` | reads 回贴到新 ref 的 BAM | ★ 唯一保留的 BAM，供 IGV + clip 检测 |
| `stitch/selected.txt` | 代表 read ID | 追溯每轮选了什么 |
| `explained.txt` | 本轮消耗的 reads | 计算 remaining 的依据 |
| `remaining.txt` | 父 remaining - 本轮 explained | 传给下一轮 mapping |
| `summary.json` | 本轮摘要 | 前端状态展示 |
| `paths/pathX.json` | 路径追溯链路 | 最终路径汇总 |

---

## 2. 全自动流程

```
round0: 初始化 seed ref
        explained  = [seed_read_id]
        remaining  = all_reads - explained
        写 summary.json

For each active round_dir:
  ┌─────────────────────────────────────────────────────┐
  │ 1. mapping                                          │
  │    minimap2 -ax map-hifi 父 ref.fa remaining reads  │
  │    → SAM → 解析                                     │
  │    → candidates.json (top 100, rescue scored)       │
  │    → mapped_reads.txt (所有比对上的 read IDs)        │
  │    → strict_reads.txt (满足 3' strict 条件)          │
  │    删除 SAM                                         │
  │    ★ 不生成 mapping BAM                             │
  └─────────────────────────────────────────────────────┘
         ↓
  ┌─────────────────────────────────────────────────────┐
  │ 2. stitch                                           │
  │    选最佳候选 → tail 拼接到父 ref 尾部 → 新 ref.fa    │
  │    mapped reads 回贴新 ref → sorted.bam (唯一 BAM)   │
  │    分类 reads: no-clip / terminal-clip / internal-clip│
  │    explained = [rep_read] + [no_clip_support_reads]  │
  │    remaining = 父 remaining - explained              │
  │    检测新 tail 区域内部 clip site (≥10 reads 支持)    │
  └─────────────────────────────────────────────────────┘
         ↓
  ┌─────────────────────────────────────────────────────┐
  │ 3. 分支判断                                         │
  │    ├─ 无内部 clip → round{N+1} 继续                  │
  │    └─ 有内部 clip → round{N+1}_1, round{N+1}_2 ...  │
  │        每个分支从父 remaining 出发独立继续             │
  └─────────────────────────────────────────────────────┘
         ↓
  ┌─────────────────────────────────────────────────────┐
  │ 4. 终止条件（任一满足即停止该路径）                    │
  │    · remaining.txt 为空 → STOP_NO_REMAINING_READS    │
  │    · 无 strict 3' reads → STOP_NO_STRICT_3PRIME      │
  │    · 无 rescue candidate → STOP_NO_RESCUE_CANDIDATE  │
  │    · no-clip support < 20 → STOP_LOW_NOCLIP_SUPPORT   │
  │    · 达到 50 轮 → STOP_MAX_ROUNDS                     │
  └─────────────────────────────────────────────────────┘
```

---

## 3. remaining.txt 传递机制

```
all_reads = 全量 read IDs

round0: remaining = all_reads - seed_read
           ↓
round1: remaining reads → minimap2 vs round0/ref.fa
        stitch → explained = [rep_read, no_clip_1, no_clip_2, ...]
        remaining = 父 remaining - explained
           ↓
    ┌──────┴──────┐
    ↓             ↓
round2          round2_1        ← 两个分支从同一个 remaining 池出发
  用父 remaining   用父 remaining
    ↓
  ...
```

> **关键**：每轮 explained 从 remaining 中删除，remaining 逐渐缩小。虽然实际缩减有限（多数 reads 没有 strict 3' 贴边），但避免了在原脚本中「每轮对全量 reads 重新比对」的浪费。

---

## 4. clip site 分支检测

沿用原脚本逻辑，**只检测新 tail 区域的内部 clip site**。

| 步骤 | 说明 |
|------|------|
| 1. 遍历 stitch BAM | 只关注有 soft/hard clip 的 reads |
| 2. 方向过滤 | 正链只看 trailing clip，负链只看 leading clip |
| 3. 长度过滤 | clip 长度 ≥ 300 bp |
| 4. 位置过滤 | clip site 必须在**新拼接 tail 区域**（site > base_ref_len），旧 ref 区域的 clip 忽略 |
| 5. 聚类 | 窗口 100bp 内聚类 |
| 6. 支持度 | 每个 site 至少 10 条不同 reads 支持 |
| 7. 分支 | 每个合格 site → 一个子轮 `round{N+1}_{site_index}` |

---

## 5. rescue tier 代表 read 选择

继承原脚本的 rescue tier gradient：

| Tier | min_aln | min_tail | identity 尝试 |
|------|---------|----------|--------------|
| tier1 | 5000 | 3000 | 0.98, 0.95, 0.90, 0.85, 0.80 |
| tier2 | 5000 | 2000 | 同上 |
| tier3 | 5000 | 1000 | 同上 |
| tier4 | 4000 | 1000 | 同上 |
| tier5 | 3000 | 1000 | 同上 |

Score 公式：
```
score = min(aln_len, ALN_CAP)
      + min(tail_len, TAIL_CAP)
      + IDENTITY_WEIGHT * (identity - idcut)
      + mapq_bonus
```

排序：`(score, tail_len, aln_len, identity)` 降序，最高分为代表 read。

---

## 6. strict 3' 筛选条件

| 参数 | 值 | 含义 |
|------|-----|------|
| `MAX_SUFFIX` | 200 | read 比对后 ref 右端剩余 ≤ 200bp |
| `MAX_PREFIX` | 200 | read 5' 端未比对长度 ≤ 200bp |

只有同时满足两个条件的 read 才进入 rescue scoring 和 clip 分析。

---

## 7. 关键阈值汇总

| 参数 | 值 | 用途 |
|------|-----|------|
| `CLIP_SITE_WINDOW` | 100 | clip site 聚类窗口 |
| `CLIP_SITE_MIN_SUPPORT` | 10 | clip site 最少 reads 数 |
| `MIN_CLIP` | 300 | 识别分支 clip 的最小 clip 长度 |
| `INTERNAL_CLIP_MIN_FOR_BAM` | 100 | 分类 no-clip/internal-clip 的最小 clip 长度 |
| `TERMINAL_END_WINDOW` | 1000 | ref 3' 端 1000bp 内 clip 视为 terminal |
| `CANDIDATE_MIN_STRICT_MAP_SUPPORT` | 10 | 候选 ref 最少 strict reads 回贴数 |
| `FINAL_MIN_NOCLIP_SUPPORT` | 20 | final ref 最少 no-clip reads 数 |
| `MAX_ACTIVE_PATHS` | 200 | 最多同时 active 路径数 |
| `MAX_ROUNDS` | 50 | 每条路径最多延伸轮数 |

---

## 8. paths/pathX.json 格式

```json
{
  "id": "path1",
  "rounds": ["round0", "round1", "round2"],
  "final_ref": "round2/stitch/ref.fa",
  "final_ref_len": 45000,
  "total_rounds": 3,
  "status": "complete",
  "stop_reason": "STOP_NO_REMAINING_READS"
}
```

分支路径：
```json
{
  "id": "path2",
  "rounds": ["round0", "round1", "round2_1", "round3"],
  "final_ref": "round3/stitch/ref.fa",
  "parent_path": "path1",
  "split_round": "round2_1",
  "status": "active"
}
```

---

## 9. summary.json 格式

```json
{
  "round": "round1",
  "parent_round": "round0",
  "parent_ref": "round0/ref.fa",
  "ref_len": 12000,
  "total_mapped": 45000,
  "strict_count": 380,
  "candidate_count": 100,
  "rep_read": "SRR10238608.1049898",
  "tail_len": 3200,
  "new_ref_len": 15000,
  "no_clip_count": 85,
  "internal_clip_count": 12,
  "terminal_clip_count": 40,
  "explained_count": 86,
  "remaining_count": 49919,
  "clip_sites": [
    {"site": 14000, "support": 25, "mode": "internal"},
    {"site": 14500, "support": 18, "mode": "internal"}
  ],
  "branch_children": ["round2_1", "round2_2"]
}
```

---

## 10. 内存/存储优化

| 策略 | 说明 |
|------|------|
| SAM 立即删除 | minimap2 输出 SAM → pysam 解析 → 删除 SAM |
| mapping 不生成 BAM | mapping 阶段只提取文本 ID 列表，不排序不索引 |
| 只保留 stitch BAM | 全程唯一的 BAM 文件，供 IGV + clip 检测 |
| 不存 PAF | 直接从 SAM 解析，不额外写 PAF |
| 中间 FASTQ 用完即删 | seqtk 提取 subset → minimap2 → 删除 FASTQ |
| candidates 只存 top 100 | JSON ~50KB |
| remaining.txt 逐轮递减 | 文本文件，不需在内存中维护 |

---

## 11. 与当前 Demo B 的差异

| | 当前 Demo B | 新方案 |
|---|---|---|
| mapping 产出 | BAM + candidates | candidates + mapped_reads.txt + strict_reads.txt |
| BAM 数量 | 2（mapping + stitch） | 1（仅 stitch） |
| 每轮比对范围 | 全量 FASTQ | ★ 剩余 reads（remaining.txt） |
| ref 引用方式 | copy 到各目录 | 引用父轮 stitch/ref.fa |
| 分支 | 不支持 | ★ 支持 |
| 模式 | 半自动（手动操作） | ★ 全自动 |
| 目录命名 | round_1, round_2 | round1, round2, roundX_Y |
| IGV BAM | stitch/sorted.bam | stitch/sorted.bam（同） |

---

## 12. 实施计划

### Phase 1: 后端核心逻辑
- [ ] `init_round0()` — 提取 seed ref，写 summary.json / explained.txt / remaining.txt
- [ ] `run_mapping()` — minimap2 → SAM 解析 → candidates.json / mapped_reads.txt / strict_reads.txt
- [ ] `run_stitch()` — 选代表 read → 拼接 → ref.fa → 回贴 BAM → clip 检测 → explained.txt / remaining.txt
- [ ] `detect_clip_sites()` — 从 BAM 检测新 tail 区域内部 clip site
- [ ] `auto_run()` — 全自动循环，管理 active rounds 和终止条件

### Phase 2: 前端适配
- [ ] 移除 mapping BAM 相关 URL 构造
- [ ] 适配新目录命名 (round1, round2_1)
- [ ] 前端自动轮询或 WebSocket 展示自动运行进度
- [ ] paths 路径选择器

### Phase 3: 分支支持
- [ ] `spawn_branch_rounds()` — 从 clip site 生成 roundX_Y
- [ ] remaining.txt 在分支间的正确传递
- [ ] paths/pathX.json 的生成和更新
