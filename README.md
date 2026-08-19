# YUNSHAO Hamiltonian Graph Generator V0.2

云韶图生成器 · 多图族全量生成器（Multi-family Graph Generator）

---

## English

### Overview
YUNSHAO Hamiltonian Graph Generator V0.2 is a multi-family graph generator designed to cover every graph family that the YUNSHAO Hamiltonian Path Solver can solve. Select a family → set parameters → generate → feed directly into the solver (strict / generalized walk mode) or export edge lists in multiple formats.

### Features
- **20+ graph families** across 6 categories:
  - Random: Erdős–Rényi (G(n,p) / G(n,m)), Barabási–Albert (scale-free), Configuration Model, Random Geometric
  - Small-world: Watts–Strogatz, Newman–Watts
  - Regular: Complete K_n, Cycle, 2D Grid, 3D Grid, Tree / Random Tree, Bipartite, Wheel
  - Special: Knight's Tour, Friendship (Windmill), Crown, Möbius Ladder, Random Tree
  - Structural (12 built-in): Cycle, Path, Wheel, Ladder, Prism, Möbius, Generalized Petersen, Lollipop, Barbell, Torus, Hypercube, etc.
  - Import: edge list / GraphML / GML / Pajek / MTX / DIMACS
- **Solver-compatible output**: `# V=<n>` comment header + plain edge list (u<v, 0-based)
- **Cython-accelerated core** (`gen_core.pyd`) for large-N families (1e6/1e7/1e8 verified, seed-identical to NetworkX edge-by-edge)
- **GUI**: tkinter + ttk, family dropdown + dynamic parameter panel
- Deterministic: same seed → same graph (verified against NetworkX)

### Usage
1. Launch the EXE
2. Choose graph family from the dropdown
3. Set parameters (N, p, seed, etc.)
4. Click Generate
5. Save as edge list (or feed to the solver directly)

### Requirements
- Windows x64
- No installation needed (standalone EXE)

### Version
- V0.2 (2026-08-16): multi-family upgrade; Cython core integration
- V0.1: BA scale-free + structural graphs only

---

## 中文

### 简介
云韶图生成器 V0.2 是一个多图族全量生成器，覆盖范围 = 云韶哈密顿路径求解器能求的图全集。选图族 → 设参数 → 生成 → 直接喂给求解器（严格哈密顿 / 广义walk双模式），或导出多种格式的边列表。

### 功能特性
- **20+ 图族，6 大类**：
  - 随机：ER随机图（G(n,p) / G(n,m)）、BA无标度、配置模型、随机几何图
  - 小世界：Watts-Strogatz、Newman-Watts
  - 规则：完全图 K_n、环图、2D网格、3D网格、树/随机树、二部图、轮图
  - 特殊：骑士图、友谊图（风车）、皇冠图、莫比乌斯梯、随机树
  - 结构（12种内置）：环/路径/轮/梯/棱柱/莫比乌斯/广义Petersen/Lollipop/Barbell/Torus/Hypercube等
  - 导入：边列表 / GraphML / GML / Pajek / MTX / DIMACS
- **与求解器兼容的输出**：`# V=<n>` 注释头 + 纯边列表（u<v，0-based）
- **Cython加速核心**（`gen_core.pyd`）：大N图族专用（1e6/1e7/1e8已验证，同seed与NetworkX逐边一致）
- **GUI**：tkinter + ttk，图族下拉框 + 动态参数区
- 确定性：同seed → 同图（与NetworkX逐边比对验证）

### 使用方法
1. 启动EXE
2. 从下拉框选择图族
3. 设置参数（N、p、seed等）
4. 点击生成
5. 保存为边列表（或直接喂给求解器）

### 运行环境
- Windows x64
- 免安装（独立EXE）

### 版本
- V0.2（2026-08-16）：多图族升级；Cython核心集成
- V0.1：仅BA无标度 + 结构图

---

## License / 许可
Contact: dadaosizhishi2026
