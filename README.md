# YUNSHAO Hamiltonian Path Datasets & Validator

> **About · 关于作者** — Maintained by the discoverer of a special mathematical system (meta-structure framework). Every paper ships with its own evidence chain: data, code, and an independent validator. Nothing here asks you to trust; everything can be checked. / 由特殊数学体系的发现者维护。每篇论文自带完整证据链（数据、代码、独立验证器）。这里不要求你信任，一切皆可验证。



云韶哈密顿路径数据集与验证器

**This repository provides:** / 本仓库提供：

- **Path solution files** produced by our heuristic solver on public benchmark graph families (generalized Hamiltonian path / full-cover walks). / 由我们的**启发式求解器**在公开基准图族上生成的**路径求解文件**（广义哈密顿路径 / 全覆盖遍历）。
- **A standalone validator** to independently check any path file against its graph. / 一个**独立验证器**，可对任意路径文件对照原图独立校验。
- **A graph generator** supporting 20+ graph families. / 一个**图生成器**，支持 20+ 种图族生成。

> ⚠️ **No claim about the strict Hamiltonian path problem is made.** Whether a candidate file is a valid strict Hamiltonian path is exactly what the validator (and any third party) can independently determine. / ⚠️ **我们不对严格哈密顿路径问题做任何声称。** 某个候选文件是否构成有效的严格哈密顿路径，正是验证器（以及任何第三方）可以独立判定的。

---

## 1. Terminology / 术语定义

| Term / 术语 | Definition / 定义 |
|---|---|
| **Strict Hamiltonian path / 严格哈密顿路径** | A simple path visiting **every vertex exactly once** (no repeats, no jumps). / 访问**每个顶点恰好一次**的简单路径（无重复、无跳边）。 |
| **Generalized Hamiltonian path / 广义哈密顿路径 (full-cover walk / 全覆盖遍历)** | A walk that **covers every vertex at least once**, possibly revisiting vertices (edge-valid moves only). / 一种**覆盖每个顶点至少一次**的遍历，允许重复访问顶点（仅沿图中真实存在的边移动）。 |

Our solver currently works on the **generalized** variant. We do not claim it solves the strict variant. / 我们的求解器目前针对的是**广义**变体。我们不声称它解开了严格变体。

---

## 2. Repository Layout / 仓库结构

```
datasets/                           # Small path solution files (in-repo, ≤20 MB)
│                                   # 小文件（仓库内，≤20 MB）
├── BA_scale_free_N10000_m3_seed42/
├── BA_scale_free_N1000000_m3_seed42_run210647/
├── BA_scale_free_N1000000_m3_seed42_run210852/
└── ...                             # Larger files (>20 MB) are published via GitHub Releases
                                    # 大文件（>20 MB）通过 GitHub Releases 发布
```

**Every dataset folder contains the same 5 file types:** / **每个数据集文件夹包含相同的 5 类文件：**

| File / 文件 | Description / 说明 |
|---|---|
| `graph.txt` | The original graph (edge list). / 原始图（边列表）。 |
| `path.txt` | The path solution (vertex sequence). / 路径解（顶点序列）。 |
| `path_detail.txt` | Detailed walk: step-by-step moves with edge checks. / 遍历明细：逐步移动及边校验。 |
| `report.txt` | Solver run report (coverage stats etc.). / 求解器运行报告（覆盖率等统计）。 |
| `report_graph.txt` | Graph-side report of the run. / 运行对应的图侧报告。 |

> **File name convention / 文件命名规范：** `{family}_{N}_{params}_seed{seed}_run{timestamp}` — e.g. `BA_scale_free_N10000_m3_seed42` = Barabási–Albert scale-free graph, 10,000 vertices, each new node attaches `m=3` edges, random seed 42.

---

## 3. Datasets / 数据集清单

All datasets were generated on **BA (Barabási–Albert) scale-free graphs** and a **random regular graph**. / 所有数据集基于 **BA（巴拉巴西–阿尔伯特）无标度图**与一个**随机正则图**生成。

### 3.1 Small files (in this repo) / 小文件（本仓库内）

| Dataset / 数据集 | Vertices / 节点数 | Notes / 备注 |
|---|---|---|
| `BA_scale_free_N10000_m3_seed42` | 10,000 | BA, m=3, seed 42 — all 5 files in repo |
| `BA_scale_free_N1000000_m3_seed42_run210647` | 1,000,000 | BA, m=3, seed 42 — `path.txt` & `report.txt` in repo |
| `BA_scale_free_N1000000_m3_seed42_run210852` | 1,000,000 | BA, m=3, seed 42 (second run) — `path.txt` & `report.txt` in repo |

### 3.2 Larger files (GitHub Releases) / 较大文件（GitHub Releases）

Files larger than 20 MB are published as **Release assets** (GitHub API limit). Asset naming = `{dataset_folder}_{file_name}`, e.g. `BA_scale_free_N1000000_m3_seed42_run210647_graph.txt`. / 大于 20 MB 的文件以 **Release 资产** 形式发布（GitHub API 限制）。资产命名 = `{数据集目录}_{文件名}`。

| Dataset / 数据集 | Vertices / 节点数 | Release assets / Release 资产 |
|---|---|---|
| `BA_scale_free_N1000000_m3_seed42_run210647` | 1,000,000 | `_graph.txt`, `_path_detail.txt`, `_report_graph.txt` |
| `BA_scale_free_N1000000_m3_seed42_run210852` | 1,000,000 | `_graph.txt`, `_path_detail.txt`, `_report_graph.txt` |
| `BA_scale_free_N10000000_m3_seed42` | 10,000,000 | `_graph.txt` (452 MB), `_path.txt` (97 MB), `_path_detail.txt` (304 MB), `_report.txt` (97 MB), `_report_graph.txt` (482 MB) |
| `Random_regular_N10000000_deg4_seed42` | 10,000,000 | `_graph.txt` (316 MB), `_path.txt` (107 MB), `_path_detail.txt` (392 MB), `_report.txt` (107 MB), `_report_graph.txt` (336 MB) |

> **How to get the larger files:** open the **Releases** page of this repository, download the assets, and rename/place them into the matching folder under `datasets/` (strip the `{dataset_folder}_` prefix from asset names). / **如何获取较大文件：** 前往本仓库 **Releases** 页面下载资产，去掉资产名的 `{数据集目录}_` 前缀，放入 `datasets/` 下对应文件夹。

---

## 4. Validator / 验证器

`YUNSHAO_Hamiltonian_Path_Validator_v0.1.exe` — standalone validator for path files. / 独立路径文件验证器。

**What it can do / 它能做什么：**

- Load a graph edge-list file. / 加载图边列表文件。
- Load a path file (vertex sequence). / 加载路径文件（顶点序列）。
- Check every move is an existing edge (no jumps). / 校验每一步移动都对应图中真实存在的边（无跳边）。
- Count covered vertices vs. total vertices (coverage). / 统计覆盖顶点数 vs 总顶点数（覆盖率）。
- Detect repeated visits (strict-mode would reject; generalized mode allows). / 检测重复访问（严格模式将拒绝；广义模式允许）。
- Report PASS / FAIL per move and summary statistics. / 报告每一步 PASS/FAIL 与汇总统计。

**What it does NOT claim / 它不声称什么：**

- It does **not** claim the strict Hamiltonian path problem is solved. / 它**不声称**严格哈密顿路径问题已被解开。
- Whether a file is a valid **strict** Hamiltonian path is left to the validator output & third-party verification. / 某文件是否构成有效的**严格**哈密顿路径，交由验证器输出与第三方判定。

---

## 5. Graph Generator / 图生成器

`YUNSHAO_Hamiltonian_Graph_Generator_V0.2.exe` — multi-family graph generator. / 多图族图生成器。

- 20+ graph families across 6 categories: Erdős–Rényi, Barabási–Albert (scale-free), Configuration Model, random regular, structured families (grid / ring / complete / etc.), and FHCP-format imports. / 覆盖 6 大类 20+ 图族：ER 随机图、BA 无标度图、配置模型、随机正则图、结构图族（网格/环/完全图等）以及 FHCP 格式导入。
- Export edge lists in multiple formats; feed directly into the solver or validator. / 以多种格式导出边列表，可直接供给求解器或验证器。

---

## 6. How to verify a file yourself / 如何自行验证

1. Download the validator (`YUNSHAO_Hamiltonian_Path_Validator_v0.1.exe`). / 下载验证器。
2. Download a dataset folder (small files from `datasets/`, large files from **Releases**). / 下载数据集（小文件取自 `datasets/`，大文件取自 **Releases**）。
3. Open the validator, load `graph.txt` + `path.txt`, run the check. / 打开验证器，加载 `graph.txt` 与 `path.txt`，运行校验。
4. Read the report — the verdict is produced by the validator, not by us. / 阅读报告——结论由验证器给出，而非由我们给出。

---

## 7. License / 许可证

See `LICENSE`. / 见 `LICENSE`。

---

*YUNSHAO Research Institute — heuristic solver, validator, and graph generator for Hamiltonian-path-related workloads.*
*云韶研究院 —— 面向哈密顿路径相关任务的启发式求解器、验证器与图生成器。*
