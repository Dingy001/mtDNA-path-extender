# mtDNA Path Extender — Demo A（只读回放模式）

## 项目概述

本项目是一个**线粒体 mtDNA 序列 3' 端迭代延伸的桌面端交互工具**。

Demo A 是**只读回放模式**——不运行任何新计算，仅从已有的自动管线结果中加载路径数据，通过 Path Graph（路径图）、IGV BAM 可视化、Candidate Reads 表格和联动交互，让用户可以回放、审查每条路径在每一轮的延伸决策和 reads 支持证据。

## 技术栈

```
┌──────────────────────────────────────────────────────────────┐
│ 前端（TypeScript）                                           │
│   React 19       — UI 框架                                   │
│   Vite           — 构建 / 开发服务器                          │
│   React Flow     — 路径 DAG 可视化                            │
│   IGV.js         — BAM / FASTA 基因组浏览器                    │
│   TanStack Table — 候选 reads 排序/过滤表格                   │
│   Zustand        — 前端状态管理                                │
│   CSS Modules    — 样式隔离                                    │
├──────────────────────────────────────────────────────────────┤
│ 后端（Python）                                                │
│   FastAPI        — REST API 框架                              │
│   Uvicorn        — ASGI HTTP 服务器                           │
│   Pydantic       — 请求/响应数据校验                           │
│   SQLite         — Demo 索引库 (aiosqlite + WAL 模式)          │
│   pysam          — BAM/BAI/FASTA 读写                          │
│   aiofiles       — 大文件异步流式服务                           │
│   Biopython      — 序列操作                                      │
├──────────────────────────────────────────────────────────────┤
│ 外部工具                                                      │
│   minimap2       — reads 到参考序列的比对                       │
│   samtools       — BAM sort / index / faidx                    │
│   seqtk          — 从 FASTQ 提取 reads                         │
└──────────────────────────────────────────────────────────────┘
```

## 目录结构

```
interactive_path_builder/
├── start.sh                          # 一键启动脚本
├── backend/
│   ├── main.py                       # FastAPI 应用主入口，所有 API 路由
│   ├── models.py                     # Pydantic 数据模型
│   ├── database.py                   # SQLite 数据库初始化 & 连接
│   ├── indexer.py                    # 数据索引器（解析 TSV → SQLite）
│   ├── assets.py                     # 静态文件服务（HTTP Range / 206 Partial Content）
│   ├── bam_cache.py                  # BAM/BAI 内存 LRU 缓存（IGV.js 高性能服务）
│   ├── extension.py                  # 延伸计算函数库（Demo B 预备，当前不加载）
│   ├── auto_extension.py             # 自动延伸管线（Demo C 预备，当前不加载）
│   ├── requirements.txt              # Python 依赖
│   └── interactive_path_builder.db   # SQLite 数据库文件
├── frontend/
│   ├── package.json
│   ├── tsconfig.json
│   ├── vite.config.ts
│   ├── index.html
│   └── src/
│       ├── main.tsx                  # React 入口
│       ├── App.tsx                   # 主布局组件
│       ├── App.css
│       ├── index.css                 # 全局样式 & CSS Grid 布局
│       ├── api/client.ts             # 前端 API 客户端
│       ├── store/index.ts            # Zustand 全局状态
│       ├── types/index.ts            # TypeScript 类型定义
│       └── components/
│           ├── PathGraph.tsx          # React Flow 路径 DAG 图
│           ├── IGVView.tsx           # IGV.js BAM 可视化
│           ├── CandidateTable.tsx     # 候选 reads 表格（TanStack Table）
│           ├── RoundDetail.tsx        # 选中路径/轮的详细信息
│           ├── TerminalPathsPanel.tsx # 终端路径列表
│           └── ErrorBoundary.tsx      # React 错误边界
├── interactive_runs/                 # 交互运行工作目录（Demo A 下为空）
└── docs/
    ├── auto_extension_plan.md        # 自动延伸引擎方案文档
    └── demo_a_readme.md              # 本文档
```

## 数据来源

自动管线对水稻 MH63 mtDNA 数据跑出的完整结果目录：

```
full_auto_forward/
├── path_registry.tsv                # 路径注册表（父路径、分支信息等）
├── path_summary.tsv                 # 路径汇总（终止状态、ref 长度等）
├── active_paths.history.tsv         # active path 历史记录
├── stopped_paths.txt                # 已停止路径列表
├── all_reads.txt                    # 全部 read ID 列表
├── config.semiauto.tsv              # 管线配置快照
└── paths/
    └── path_XXXXXX/
        ├── path_info.tsv
        ├── status.txt
        └── round_YY/
            ├── base/
            │   └── extension_rank.strict_3prime.tsv   # 严格 3' 端候选 reads
            ├── candidate_selection.tsv   # 该轮最终候选选择
            └── final/
                ├── ref.fa
                ├── ref.fa.fai
                ├── strict_reads_vs_ref.bam
                ├── strict_reads_vs_ref.bam.bai
                ├── clip_summary.tsv       # clip 分类汇总
                ├── no_clip_reads.txt
                ├── clip_reads.txt
                └── cumulative_no_clip_reads.txt
```

## 界面布局

```
┌──────────────────────────────────────────────────────────────┐
│ Header: "mtDNA Path Extender" — Demo A                        │
├──────────────────────────────────────────────────────────────┤
│ Row 1 (full width):                                          │
│   📊 Path Graph — React Flow 绘制的路径 DAG                   │
├──────────────────────────────────────────────────────────────┤
│ Row 2 (full width):                                          │
│   IGV Alignment View — BAM + Coverage 基因组浏览               │
├──────────────────────────────────────────────────────────────┤
│ Row 3 Left (1/2):                      Right (1/2):           │
│   Selected Object / Terminal Paths      (hidden — .panel-info │
│   显示选中路径的轮次选择器和详细信息        has display:none)    │
├──────────────────────────────────────────────────────────────┤
│ Row 4 (full width):                                          │
│   Candidate Reads — TanStack Table 候选 reads 表格            │
└──────────────────────────────────────────────────────────────┘
```

四列联动逻辑：
- 点击 Path Graph 节点 → 加载该路径的所有轮次 → 自动选择第一个有 BAM 的轮次
- 点击轮次按钮 → 加载该轮的 candidate reads 表格 → IGV 加载对应 BAM
- 点击候选 read → 不再展示 stitch preview（已移除），但数据仍在内部加载

## 后端 API 路由

| 方法 | 路由 | 说明 |
|------|------|------|
| GET | `/api/health` | 健康检查 |
| POST | `/api/projects/index` | 索引指定目录到 SQLite |
| POST | `/api/projects/auto-index` | 自动索引默认数据目录 |
| GET | `/api/projects` | 列出所有已索引项目 |
| GET | `/api/projects/{id}/graph` | 获取路径 DAG（节点 + 边） |
| GET | `/api/projects/{id}/terminal-paths` | 获取终端（已完成/停止）路径 |
| GET | `/api/projects/{id}/paths/{path_id}` | 获取单个路径详情 |
| GET | `/api/projects/{id}/paths/{path_id}/rounds` | 列出路径的所有轮次 |
| GET | `/api/projects/{id}/paths/{path_id}/rounds/{round_no}` | 获取单轮详情（含 clip summary 和 candidate selection） |
| GET | `/api/projects/{id}/paths/{path_id}/rounds/{round_no}/candidates` | 获取候选 reads 列表（可排序） |
| GET | `/api/projects/{id}/paths/{path_id}/rounds/{round_no}/preview-stitch/{candidate_id}` | T拼接预览计算 |
| GET | `/api/projects/{id}/paths/{path_id}/rounds/{round_no}/selections` | 获取 candidate_selection 数据 |
| POST | `/api/projects/{id}/paths/{path_id}/rounds/{round_no}/regenerate-bam` | 重新生成 BAM（通过 minimap2） |
| GET | `/api/assets/{asset_id}` | 静态文件服务（支持 HTTP Range 206） |
| GET | `/api/cache/stats` | BAM 缓存统计 |
| POST | `/api/cache/preload` | 手动预加载 BAM 到内存缓存 |

## 数据库表结构

6 张表：

| 表名 | 主要字段 | 说明 |
|------|---------|------|
| `projects` | id, name, root_path, fastq_path | 索引项目 |
| `paths` | path_id, parent_path_id, split_round, split_mode, status, final_ref_len, ... | 路径节点 |
| `rounds` | id, path_id, round_no, ref_fa, bam, bai, has_clip_summary, has_candidates | 每轮数据 |
| `candidates` | id, round_id, read_id, score, tail_len, identity, aln_len, mapq, ... | 候选延伸 reads（预打分） |
| `candidate_selections` | id, round_id, mode, rep_read, no_clip_reads, clip_reads, status, ... | 该轮的候选选择汇总 |
| `clip_summaries` | id, round_id, metric, count, ratio | clip 分类统计 |
| `operations` | operation_id, path_id, round_no, action, note | 操作记录（预留） |
| `assets` | asset_id, file_path, file_size, mime_type | 静态文件索引 |

## 数据索引流程

`indexer.py` 的 `index_project()` 函数：

1. 在 `projects` 表中创建项目记录
2. 解析 `path_registry.tsv` → 插入 `paths` 表
3. 解析 `path_summary.tsv` → 合并路径终止状态（BRANCHED、STOP_* 等）
4. 遍历 `paths/path_XXXXXX/` 目录：
   - 扫描每个 `round_YY/` 子目录
   - 发现 `final/ref.fa`、`final/strict_reads_vs_ref.bam` 等文件 → 写入 `assets` 表
   - 解析 `base/extension_rank.strict_3prime.tsv` → 按打分公式预计算 score → 写入 `candidates` 表
   - 解析 `candidate_selection.tsv` → 写入 `candidate_selections` 表，标记 accepted read
   - 解析 `final/clip_summary.tsv` → 写入 `clip_summaries` 表

### 打分公式

```text
score = identity × 5000
      + min(aln_len, 10000)
      + min(tail_len, 10000)
      - min(ref_suffix, 10000)
      - min(read_prefix, 10000)
      + no_clip_reads × 100
      - clip_reads × 20
```

### 数据库特性

- **WAL 模式**（`PRAGMA journal_mode=WAL`）：读写不互锁
- **busy_timeout=5000**：写入冲突时等待最多 5 秒
- **外键约束**（`PRAGMA foreign_keys=ON`）

## 静态文件服务（IGV.js 兼容）

IGV.js 通过 HTTP Range 请求加载 BAM/BAI 文件。`assets.py` 实现的 `stream_asset()` 函数：

- 解析 `Range: bytes=START-END` 请求头
- 返回 `206 Partial Content` + `Content-Range` 头（IGV.js 硬需求）
- BAM/BAI 文件优先从 **内存 LRU 缓存**（`BamCache`）读取，miss 回落异步磁盘流式读取
- BAM 缓存上限 500 MB，LRU 逐出策略，命中率可查 `/api/cache/stats`

## BAM 重新生成

当日久存储中 BAM 文件被删除（为节省空间），只要 `final/ref.fa` 和 `final/*_reads.txt` 仍存在，可以通过调用 `POST .../regenerate-bam` 来重新运行 minimap2 + samtools 生成 BAM/BAI 文件，并自动更新 SQLite 索引。

## 前端数据流

```
App.tsx (主布局)
  │
  ├─ Zustand Store (store/index.ts)
  │    全局状态：projectId, graph, selectedPathId, selectedRoundNo,
  │              roundDetail, candidates, stitchPreview, loading, error
  │
  ├─ API Client (api/client.ts)
  │    封装所有后端 REST 调用，单例 export { api }
  │
  └─ Components
       ├─ PathGraph          → 读取 graph，点击 → setSelectedPathId + 加载 rounds
       ├─ IGVView           → 当 roundDetail 变化时，创建 IGV.js browser 加载 BAM
       ├─ RoundDetail        → 显示路径信息 + 轮次选择器按钮
       ├─ CandidateTable     → TanStack Table，支持列排序，点击行加载 stitchPreview
       ├─ TerminalPathsPanel → 未选中路径时，展示终端路径列表（按 ref 长度排序）
       └─ ErrorBoundary      → 捕获子组件渲染异常，显示错误信息
```

## 启动方式

```bash
cd interactive_path_builder
bash start.sh
```

启动脚本依次：
1. 杀掉残留进程
2. 启动 FastAPI 后端（端口 8765）
3. 等待后端就绪（`curl /api/health`）
4. 启动 Vite 前端开发服务器（端口 5173）

打开浏览器访问 `http://localhost:5173` 即可使用。

## 已知限制

- `extension.py` 和 `auto_extension.py` 仍在仓库中，但 `main.py` 不再导入它们——是为后续 Demo B/C 阶段保留的
- `interactive_runs/` 目录下的 `all_reads.txt` 是数据缓存，测试产物已清理
- `.panel-info`（Selected Object 面板）当前 CSS 设为 `display: none`，路径详情改为通过点击路径后在轮次选择器中查看
- TypeScript 类型 `StitchPreview` 仍在 store/types 中定义，但前端的 StitchPreview 组件已删除——后续可按需恢复
