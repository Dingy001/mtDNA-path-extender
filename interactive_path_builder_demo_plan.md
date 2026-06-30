# 交互式 mtDNA 路径延伸软件 Demo 实施方案

## 一、技术栈全景

```text
┌──────────────────────────────────────────────────────────────────────┐
│                         PC 桌面端软件总览                            │
│                                                                      │
│  ┌─ 前端（TypeScript）────────────────────────────────────────────┐   │
│  │ React 19                 ← UI 框架                              │   │
│  │   ├─ TypeScript strict   ← 类型安全                             │   │
│  │   ├─ Vite                ← 构建工具 / 开发服务器                 │   │
│  │   ├─ React Flow          ← 路径树 / 分支 DAG 可视化              │   │
│  │   ├─ IGV.js              ← BAM / FASTA / coverage 可视化         │   │
│  │   ├─ TanStack Table      ← 候选 reads / score 表格               │   │
│  │   ├─ Zustand             ← 前端状态管理                          │   │
│  │   ├─ ECharts             ← support / score / clip 统计图         │   │
│  │   └─ CSS Modules         ← 样式隔离                              │   │
│  └────────────────────────────────────────────────────────────────┘   │
│                                │                                     │
│                                │ HTTP /api JSON                      │
│                                ▼                                     │
│  ┌─ 后端（Python）───────────────────────────────────────────────┐    │
│  │ FastAPI                  ← REST API 框架                         │    │
│  │   ├─ Uvicorn             ← ASGI HTTP 服务                         │    │
│  │   ├─ Pydantic            ← 请求 / 响应数据校验                    │    │
│  │   ├─ SQLite              ← demo 索引库                            │    │
│  │   ├─ pandas              ← TSV / 表格解析                         │    │
│  │   ├─ pysam               ← BAM / BAI / FASTA 读写与区间查询       │    │
│  │   ├─ Biopython           ← FASTA / FASTQ / reverse-complement     │    │
│  │   └─ aiofiles            ← 大文件 / 静态资源异步服务              │    │
│  └────────────────────────────────────────────────────────────────┘    │
│                                │                                     │
│                                │ 文件索引 / 任务提交 / 结果回收       │
│                                ▼                                     │
│  ┌─ 数据与计算层─────────────────────────────────────────────────┐    │
│  │ 现有结果目录                                                   │    │
│  │   /share/home/yding25/mtDNA/MH63_auto/full_auto_forward         │    │
│  │                                                               │    │
│  │ 外部工具                                                       │    │
│  │   ├─ minimap2             ← reads 到当前 ref 的比对              │    │
│  │   ├─ samtools             ← BAM sort / index / depth / faidx     │    │
│  │   ├─ seqtk                ← 从 FASTQ 提取 reads                  │    │
│  │   └─ rsync / scp          ← 只同步当前需要的 BAM/FASTA/TSV        │    │
│  │                                                               │    │
│  │ 集群任务                                                       │    │
│  │   └─ 调度系统提交 mapping / scoring，不在登录节点直接跑任务     │    │
│  └────────────────────────────────────────────────────────────────┘    │
│                                │                                     │
│                                ▼                                     │
│  ┌─ 桌面打包─────────────────────────────────────────────────────┐    │
│  │ Electron                 ← 桌面壳，集成 React + 本地后端          │    │
│  │ electron-builder         ← Windows 可安装包 / 便携包             │    │
│  │ Python sidecar           ← 随桌面端启动 FastAPI 后端             │    │
│  └────────────────────────────────────────────────────────────────┘    │
└──────────────────────────────────────────────────────────────────────┘
```

## 二、技术选型说明

### 前端

推荐使用 `Electron + React + TypeScript + IGV.js`。

原因：

- `IGV.js` 原生运行在浏览器环境，适合嵌入 Electron。
- `React Flow` 适合做 seed、round、branch 组成的路径 DAG。
- `TanStack Table` 适合候选 reads 排名、打分、过滤、排序。
- `TypeScript strict` 能降低复杂交互状态下的数据结构错误。
- Electron 对本地文件、后端 sidecar、桌面打包支持成熟。

不建议第一版使用纯 Python GUI，例如 PyQt / Tkinter。原因是 IGV-like BAM 可视化会难很多，最终仍可能要嵌浏览器。

#### Electron + Python sidecar 进程生命周期

Electron 启动时需自动拉起 Python FastAPI 后端进程，关闭时需优雅终止：

```typescript
// Electron main process
const { spawn } = require('child_process');
let backendProcess: ChildProcess | null = null;

function startBackend(): void {
  // PORT=0 让 OS 分配空闲端口，避免端口冲突
  backendProcess = spawn('python', ['backend/main.py'], {
    env: { ...process.env, PORT: '0' },
  });
  // 将实际端口写入临时文件供前端读取
  backendProcess.stdout?.on('data', (data) => {
    const match = data.toString().match(/PORT=(\d+)/);
    if (match) storePort(match[1]);
  });
  // 崩溃后自动重启
  backendProcess.on('exit', (code) => {
    if (code !== 0) setTimeout(startBackend, 2000);
  });
}

app.on('before-quit', () => {
  backendProcess?.kill('SIGTERM');  // 优雅关闭
});
```

关键点：
- **端口分配**：使用 `PORT=0` 让 OS 分配空闲端口，避免多实例冲突。
- **崩溃恢复**：Python 进程异常退出后 2 秒自动重启。
- **优雅关闭**：`app.on('before-quit')` 中发送 `SIGTERM`，给予后端足够时间完成当前请求并关闭 SQLite；超时 5 秒后 `SIGKILL`。
- **启动检测**：Electron 启动时检查是否有残留的 Python 进程，先清理再启动。

### 后端

推荐使用 `Python FastAPI`。

原因：

- 现有 pipeline 是 Python 脚本，逻辑可复用。
- 解析 `TSV/FASTA/BAM/PAF` 更方便。
- 可以封装 minimap2、samtools、seqtk。
- 可以把远端文件和本地缓存统一包装成 API。
- 后续接入集群调度系统更自然。

### 数据库

Demo 阶段推荐 `SQLite`。

原因：

- 部署简单，桌面端可以直接携带。
- 适合保存 path graph、round、candidate、operation 这些结构化索引。
- 现有大文件仍保留在文件系统，不需要塞进数据库。

如果后续要多人协作、服务端部署，再考虑 PostgreSQL。

### BAM/IGV 文件服务

IGV.js 需要通过 URL 访问：

```text
ref.fa
ref.fa.fai
reads.bam
reads.bam.bai
```

因此后端需要提供：

```text
GET /assets/{asset_id}
```

并保证 BAM/BAI 支持 HTTP Range 访问。Demo 阶段可以先用本地缓存文件，后续再优化远端流式读取。

#### HTTP Range 实现要点

IGV.js 加载 BAM 时依赖 HTTP `Range` 请求头，后端必须正确响应 `206 Partial Content`：

```python
from fastapi.responses import StreamingResponse

@app.get("/assets/{asset_id}")
async def get_asset(asset_id: str, request: Request):
    file_path = resolve_asset_path(asset_id)
    file_size = file_path.stat().st_size
    range_header = request.headers.get("range")
    if range_header:
        start, end = parse_range(range_header, file_size)
        return StreamingResponse(
            file_range(file_path, start, end),
            status_code=206,
            headers={
                "Content-Range": f"bytes {start}-{end}/{file_size}",
                "Accept-Ranges": "bytes",
            }
        )
    return FileResponse(file_path)
```

关键点：
- 必须返回 `206` 而非 `200`，否则 IGV.js 认为服务端不支持 Range 而拒绝加载 BAM。
- `Content-Range` 格式必须精确，否则浏览器或 IGV.js 解析失败。
- Demo 阶段优先使用本地缓存文件，减少远端 I/O 延迟；后端提供统一 `GET /assets/{asset_id}` 入口。

## 三、产品目标

这个软件的目标不是单纯展示已有结果，而是构建一个“交互式半自动路径延伸工作台”。

核心工作流：

```text
seed
  → 用所有 reads 或剩余 reads 比对当前 ref
  → IGV 展示 reads 支持情况
  → 对可延伸 reads 过滤和打分
  → 高亮最高分 read
  → 用户选择 read 或 branch candidate
  → 预览 overlap 拼接结果
  → 确认后生成下一轮 ref
  → 遇到 clip 时回退到分叉点，生成多条 path 分支
```

软件最终应回答三个问题：

1. 这条路径是如何从 seed 一步步延伸出来的？
2. 每一步选择某条 read 的证据是什么？
3. 每条最终路径的 reads 支持是否可靠？

## 四、整体界面设计

不要做四个割裂界面，而是做一个以路径图为主线的综合工作台。

```text
┌─────────────────────────────────────────────────────────────────────┐
│ Path Graph：seed → round → branch → final path                      │
│ 点击 node / edge 后，下面所有区域联动                               │
├───────────────────────────────────────────┬─────────────────────────┤
│ IGV Alignment View                         │ Selected Object Panel   │
│ 当前 ref + 当前 BAM + coverage             │ path / round / edge 信息 │
├───────────────────────────────────────────┼─────────────────────────┤
│ Candidate Reads Table                      │ Stitch Preview           │
│ score / tail_len / identity / clip support │ overlap + new tail        │
└───────────────────────────────────────────┴─────────────────────────┘
```

### 点击 seed / round node

显示该轮：

- 当前 reference。
- 当前 BAM / PAF。
- candidate reads。
- clip / no-clip 统计。
- 是否已经接受某个 candidate。

### 点击 path edge

显示这条边代表的操作：

- 父路径。
- 子路径。
- split round。
- split mode：`normal` / `clip_branch`。
- split clip site。
- selected representative read。
- 当时的 score snapshot。

### 点击 candidate read

执行联动：

- 表格中高亮该 read。
- IGV 自动跳转到该 read 对应区域。
- 右侧显示 stitch preview。
- 用户可点击”接受并延伸”。

### IGV.js Electron 兼容配置

IGV.js 在 Electron 中需额外配置才能正常加载 BAM：

```typescript
// Electron BrowserWindow 配置
const win = new BrowserWindow({
  webPreferences: {
    nodeIntegration: false,      // 必须关闭，IGV.js 依赖浏览器 API
    contextIsolation: true,      // 安全隔离
    webSecurity: false,          // Demo 阶段允许跨域访问本地 BAM 文件
  }
});
// 若后端已配置 CORS，则 webSecurity 可保持 true
```

注意：
- `nodeIntegration: false` 是必需的，IGV.js 在 Node.js 环境中的某些模块会异常。
- 后端 FastAPI 需配置 CORS 中间件，允许 Electron 的 `file://` 或 `http://localhost` 来源。
- Demo 阶段可先用 `webSecurity: false` 快速验证，正式版应通过正确配置 CORS 头解决。

## 五、现有数据适配评估

当前目录：

```text
/share/home/yding25/mtDNA/MH63_auto/full_auto_forward
```

已经具备非常好的数据基础。

### 1. 路径树数据

可用文件：

```text
path_registry.tsv
path_summary.tsv
active_paths.history.tsv
stopped_paths.txt
```

可解析字段：

- `path_id`
- `parent_path_id`
- `split_round`
- `split_candidate`
- `split_mode`
- `split_clip_site`
- `split_rep_read`
- `status`
- `final_ref_len`

适配结论：可以直接重建已有 path DAG。

### 2. 每轮延伸数据

每条路径下有：

```text
paths/path_xxxxxx/round_yy/
```

关键文件：

```text
base/extension_rank.strict_3prime.tsv
base/extension_rank.with_flag.tsv
base/reads_vs_base_ref.paf
candidate_selection.tsv
final/candidate_info.tsv
final/clip_summary.tsv
final/ref.fa
final/ref.fa.fai
final/strict_reads_vs_ref.bam
final/strict_reads_vs_ref.bam.bai
final/no_clip_reads.txt
final/clip_reads.txt
final/cumulative_no_clip_reads.txt
```

适配结论：这些文件已经能支撑“逐轮回放 + 候选打分 + IGV 证据展示”。

### 3. 最终路径 reads 支持

可用目录：

```text
final_path_bam_support/
```

关键文件：

```text
bam/*.support_reads_vs_path.bam
bam/*.support_reads_vs_path.bam.bai
stats/*.depth_summary.tsv
stats/*.flagstat.txt
reads/*.support_reads.fastq.gz
```

适配结论：适合做 final path validation，不必第一版用于交互延伸。

### 4. GFA / edge 支持

可用文件：

```text
path_000061_round33_gfa_from_final/bam_support_by_ref_coords/edge_occurrence_support.tsv
path_000061_round33_gfa_from_final/bam_support_by_ref_coords/link_occurrence_support.tsv
final_path_gfa_bam_judgement/all_final_paths_seed_terminal_judgement.tsv
```

适配结论：适合作为第二阶段 overlay，第一版先不作为主工作流。

## 六、Demo 分阶段实施

### Demo A：只读回放模式

目标：先不跑任何新计算，只读取已有结果。

功能：

- 加载 `full_auto_forward`。
- 解析 `path_registry.tsv`。
- 绘制 path graph。
- 点击 `path_000061`。
- 显示 `round_00` 到 `round_33`。
- 点击 `round_33`。
- 显示 `candidate_selection.tsv`。
- 用 IGV.js 加载：

```text
paths/path_000061/round_33/final/ref.fa
paths/path_000061/round_33/final/strict_reads_vs_ref.bam
```

意义：验证 UI、数据索引、IGV 加载是否可行。

### Demo B：单轮交互延伸

目标：从 seed 或某一轮 ref 出发，真实跑一轮候选发现。

功能：

- 选择当前 ref。
- 提交 mapping 任务。
- 得到 PAF/BAM。
- 解析候选 reads。
- 计算 score。
- 用户点击候选 read。
- 展示 stitching preview。
- 确认后生成新 `ref.fa`。
- 记录 operation。

意义：验证“边点击边操作”的核心闭环。

### Demo C：clip 分叉

目标：遇到 clip 时允许用户创建多个 branch。

功能：

- 识别 clip site。
- 同时展示 normal candidate 和 clip-branch candidates。
- 用户选择保留一个或多个分支。
- 创建 child paths。
- 每条 child path 独立继续延伸。

意义：验证多路径交互构建。

### Demo D：GFA 支持 overlay

目标：把最终路径和 GFA edge/link 支持整合进主图。

功能：

- 读取 edge/link support TSV。
- 在 path graph 上显示 GFA support badge。
- 点击 edge/link 后展示支持 reads。
- IGV 跳到对应坐标区域。

## 七、后端数据模型

Demo 阶段用 SQLite。

### projects

```text
id
name
root_path
fastq_path
created_at
```

### paths

```text
path_id
parent_path_id
start_round
end_round
status
final_ref
final_ref_len
final_bam
source
```

### rounds

```text
id
path_id
round_no
ref_fa
ref_fai
paf
bam
bai
accepted_candidate
accepted_mode
accepted_rep_read
clip_summary_json
```

### candidates

```text
id
path_id
round_no
candidate_id
mode
source_clip_site
rep_read
tail_len
ref_len
strict_reads
all_mapped_strict_reads
no_clip_reads
terminal_clip_reads
clip_reads
no_clip_ratio
terminal_clip_ratio
clip_ratio
internal_clip_sites
status
spawned_path
candidate_dir
score
```

### operations

每一次用户操作都要记录。

```text
operation_id
created_at
path_id
round_no
action
selected_candidate
selected_read
parent_ref
output_ref
input_reads
score_snapshot_json
status
note
```

这一点很重要，因为最终路径必须能回放、解释和复现。

#### SQLite WAL 模式与并发

Demo 阶段使用 `aiosqlite` + WAL 模式避免读写冲突：

```python
import aiosqlite
db = await aiosqlite.connect("demo.db")
await db.execute("PRAGMA journal_mode=WAL;")   # WAL：读不阻塞写
await db.execute("PRAGMA busy_timeout=5000;")  # 写冲突时等待 5s
```

- WAL（Write-Ahead Logging）模式下，读操作不阻塞写操作。
- `busy_timeout` 避免多个写请求同时到达时的 `database is locked` 错误。
- FastAPI + Uvicorn 在 Demo 阶段使用 single worker，天然串行化，并发风险低。
- 进入 Demo B/C 引入异步后台 job 写入后，WAL + timeout 是必要保障。

## 八、后端 API 设计

### 只读索引 API

```text
POST /projects/index
GET  /projects/{project_id}/graph
GET  /projects/{project_id}/paths/{path_id}
GET  /projects/{project_id}/paths/{path_id}/rounds
GET  /projects/{project_id}/paths/{path_id}/rounds/{round_no}
GET  /projects/{project_id}/paths/{path_id}/rounds/{round_no}/candidates
GET  /assets/{asset_id}
```

### 交互延伸 API

```text
POST /rounds/{round_id}/discover-candidates
GET  /jobs/{job_id}
POST /rounds/{round_id}/preview-stitch
POST /rounds/{round_id}/accept-candidate
```

### 分叉 API

```text
POST /rounds/{round_id}/create-branches
POST /paths/{path_id}/continue
POST /operations/{operation_id}/undo
```

## 九、候选 reads 打分逻辑

第一版可以复用 `auto_multipath_forward.py` 里的核心指标。

候选 read 的主要字段：

- `identity`
- `aln_len`
- `ref_suffix`
- `read_prefix`
- `tail_len`
- `mapq`
- `no_clip_reads`
- `clip_reads`
- `terminal_clip_reads`

初始 score 可以设计为：

```text
score =
  identity * 5000
  + min(aln_len, 10000)
  + min(tail_len, 10000)
  - ref_suffix_penalty
  - read_prefix_penalty
  + no_clip_reads * 100
  - clip_reads * 20
```

注意：最高分只是推荐，不应自动接上。用户必须能手动选择。

#### Demo A 阶段评分策略

Demo A（只读回放）阶段无需实时计算，评分在项目索引时（`POST /projects/index`）预计算并存入 SQLite：

```python
# 索引阶段：解析 extension_rank.strict_3prime.tsv 逐行算分
for row in parse_tsv(extension_rank_path):
    score = (
        row.identity * 5000
        + min(row.aln_len, 10000)
        + min(row.tail_len, 10000)
        - ref_suffix_penalty(row)
        - read_prefix_penalty(row)
        + row.no_clip_reads * 100
        - row.clip_reads * 20
    )
    save_candidate_score(db, path_id, round_no, candidate_id, score)
```

- 现有 TSV 字段已覆盖评分公式所需字段，无需额外计算。
- Demo A 前端请求候选列表时直接返回 SQLite 中预存的 score，响应速度快。
- Demo B 引入真实 mapping 后，再改为实时计算或由 job 异步更新。

## 十、拼接预览

用户点击 candidate read 后，右侧展示：

```text
current ref length
candidate read length
overlap length
new tail length
new ref length
strand
identity
score
```

示意图：

```text
current ref :  ------------------------------[overlap]
candidate   :                         [overlap]+++++++++++++++
new ref     :  ------------------------------[overlap]+++++++++++++++
```

用户点击确认后：

- 写出新的 `ref.fa`。
- 生成新的 round。
- 更新 path graph。
- 写入 `operations`。

## 十一、clip 分叉逻辑

当某轮出现明显 clip site 时，不覆盖当前路径，而是生成 pending branches。

示例：

```text
current round
  ├─ normal candidate
  ├─ clip_site_0001 candidate
  └─ clip_site_0002 candidate
```

用户可以：

- 只保留 normal。
- 保留一个 clip branch。
- 同时保留多个 branch。
- 拒绝所有候选并停止该 path。

确认后：

```text
path_000001 round_06
  ├─ normal       → path_000002
  ├─ site_0001    → path_000003
  └─ site_0002    → path_000004
```

每条 child path 从自己的 ref、explained reads、remaining reads 继续走。

### Orphan branch 回收

clip 分叉可能产生大量未被继续延伸的 "orphan branch"：

```text
自动标记 stale 的条件（任一满足）：
  ├─ 该 path 超过 5 轮无用户操作
  └─ 已有 child paths 且未被用户 "pin"

stale path 在路径图中灰显，用户可一键清除或存档
清除时仅标记状态（不物理删除文件），可随时从 UI 恢复
```

- 标记为 stale 而非直接删除，保证可追溯性。
- 用户可手动 "pin" 重要分支，防止被自动标记。
- 清除时对 SQLite 做软删除（`status = 'archived'`），文件系统不变。

## 十二、计算任务与集群注意事项

正式 mapping / scoring 不应在登录节点直接跑。

推荐流程：

```text
用户点击 Run Round
  → 后端生成 job directory
  → 写入 input ref / reads list / metadata
  → 生成提交脚本
  → 通过调度系统提交
  → job 完成后索引输出
  → 前端刷新 IGV 和候选表
```

每个任务目录：

```text
interactive_runs/run_000001/
  input/
    ref.fa
    reads.txt
  output/
    reads_vs_ref.paf
    strict_reads_vs_ref.bam
    strict_reads_vs_ref.bam.bai
    extension_rank.strict_3prime.tsv
    candidate_selection.tsv
    clip_summary.tsv
  operation.json
```

Demo 阶段可以先用已有 `round_33` 文件模拟这个过程。

## 十三、推荐第一版 Demo

第一版不要一开始就做完整自动计算，建议先做：

```text
只读 replay + mock stitch preview
```

推荐样本：

```text
path_000061 round_33
```

原因是这个 round 已经有：

```text
candidate_selection.tsv
base/extension_rank.strict_3prime.tsv
final/clip_summary.tsv
final/ref.fa
final/ref.fa.fai
final/strict_reads_vs_ref.bam
final/strict_reads_vs_ref.bam.bai
```

第一版用户流程：

1. 打开项目。
2. 看到 seed 到各 path 的路径图。
3. 点击 `path_000061`。
4. 点击 `round_33`。
5. IGV 加载该轮 reads 支持。
6. 候选表高亮最高分 read。
7. 用户点击 candidate。
8. 右侧显示拼接预览。
9. 点击保存，写入一条 mock operation。

这个闭环跑通后，再接入真实 mapping 和 branch creation。

## 十四、主要风险

### IGV 加载 BAM

风险：BAM/BAI 文件较大，远端访问慢。

解决：只缓存当前选中 path/round 的 BAM、BAI、FASTA、FAI。

### 交互计算耗时

风险：每轮 minimap2/samtools 需要时间。

解决：前端显示 job 状态；计算走调度系统；完成后自动刷新。

### 分支爆炸

风险：clip branch 过多导致图复杂。

解决：分支先进入 pending 状态，只有用户确认后才正式创建 path。

### 人工选择不可复现

风险：用户手动选 read 后，之后难以解释。

解决：每次选择都写入 `operations`，保存 score snapshot 和输入输出文件。

### 跨平台路径兼容

风险：现有数据路径为 Linux 风格（`/share/home/...`），SQLite 中存储的绝对路径在 Windows 打包后失效。

解决：
- 路径不硬编码，通过项目配置（`project.root_path`）动态拼接。
- SQLite 中仅存储相对路径或唯一标识符，文件访问统一经过 `resolve_asset_path()` 函数。
- Electron 打包时通过环境变量或配置文件指定数据根目录。

### HTTP Range 实现遗漏

风险：IGV.js 加载 BAM 时必须收到 `206 Partial Content`，若后端仅返回 `200` 则 IGV.js 拒绝加载。

解决：后端必须正确解析 `Range` 请求头并返回 `206` + `Content-Range`（详见第二章 BAM/IGV 文件服务节）。

### Electron sidecar 进程泄漏

风险：Python 后端进程在 Electron 退出时未正确终止，导致端口占用或 SQLite 写损坏。

解决：
- `app.on('before-quit')` 中发送 `SIGTERM`，设置 5 秒超时后 `SIGKILL`。
- 启动时检测并清理同端口的残留进程。
- Sidecar 自身的异常退出由 Electron 的 `exit` 事件监听自动重启。

### SQLite 并发写冲突

风险：Demo B/C 引入异步后台 job（mapping、scoring）后，写入 operations 的同时前端在读取，导致 `database is locked`。

解决：启用 WAL 模式 + `busy_timeout=5000`（详见第七章 SQLite 并发节）。

## 十五、结论

该方案可行，而且现有 `full_auto_forward` 的数据结构已经非常接近所需格式。

建议路线：

```text
第一步：只读回放已有结果
第二步：实现单轮交互延伸
第三步：实现 clip 分叉
第四步：接入 GFA edge/link 支持 overlay
```

最关键的第一步不是跑新计算，而是把路径图、候选表、IGV、拼接预览这四件事做成一个联动闭环。只要这个闭环成立，后续把 mock 数据替换成真实任务输出就是工程扩展问题。
