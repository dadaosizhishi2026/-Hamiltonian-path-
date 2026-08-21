# -*- coding: utf-8 -*-
"""
families.py — 图生成器 v0.2 多图族工厂库

设计依据：图生成器v0.2设计 v1.2（2026-08-16）
范围：随机(6) + 小世界(2) + 规则(7) + 特殊(6) + 12结构图 + 36图族其余族 + 导入(6格式)
     = 38+ 图族

核心契约（兼容求解器双引擎）：
  - 输出统一经 finalize_adj()：任意生成结果 → 标准邻接表 + 统一头行
  - 头行格式：# V={N} E={M}（N=含孤立点真实节点数，M=去重自环后边数）
  - 边列表：u<v，0-based，每行一条无向边
  - 数据行必须是纯整数 edgelist（严格求解工具读文件时
    遇 # 头行会 failbit → 空图 error；因此注释头行只能放文件尾部做元信息，
    文件头部必须是纯 edgelist 或空——由 finalize_adj 的 head 参数控制）

防呆规则（§6.1）：
  - 统一 max_edges = 5e7（所有族超限拦截）
  - ER gnp 三条件联合：E≤5e7、N≤1e6、N·p≤5e5（稠密 p≥1e-4 且 N>1e5 拦）
  - Regular：预估边数 N·d/2 ≤ 5e7（MAX_EDGES 统一；2026-08-18 起大N走 gen_core Cython 配置模型）
  - K_n：N≤1000 放行 / N>1000 需二次确认
  - configuration_model 清洗后 E<理论×50% → 拒绝
  - 网格3D：E≈3·d1·d2·d3 >5e7 拦截
  - Torus/环图等稠密族同样走 max_edges

seed 确定性（§6.4）：
  - 随机族必须带 seed 参数（默认42）
  - 确定性结构图无 seed 参数
  - 同 seed 同参数 → 文件哈希一致
"""
import os
import math
import time
import random
import tempfile
import shutil
import networkx as nx

# ────────────────────────────────────────────────────────────────
# 常量
# ────────────────────────────────────────────────────────────────
MAX_EDGES = 50_000_000        # 统一最大边数（5e7）
MAX_N = 1_000_000             # ER gnp 实跑验证上限
ER_SPARSE_NP = 500_000        # ER 稀疏判据 N·p
DENSE_P = 1e-4                # ER 稠密补充判据 p 阈值
DENSE_N = 100_000             # ER 稠密补充判据 N 阈值
K_SPLIT = 1000                # K_n 两档分界


# ────────────────────────────────────────────────────────────────
# 邻接表与图转换
# ────────────────────────────────────────────────────────────────
def adj_from_nx(G):
    """networkx 图 → 邻接表 list[set]（节点重标号为 0..n-1，P0-3）"""
    nodes = list(G.nodes())
    mp = {v: i for i, v in enumerate(nodes)}
    n = len(nodes)
    adj = [set() for _ in range(n)]
    for u, v in G.edges():
        if u == v:
            continue
        iu, iv = mp[u], mp[v]
        adj[iu].add(iv)
        adj[iv].add(iu)
    return adj, n


def edges_from_adj(adj):
    """邻接表 → 排序边列表 [(u,v) u<v]（确定性：同adj同输出）"""
    E = []
    for u in range(len(adj)):
        for v in adj[u]:
            if v > u:
                E.append((u, v))
    E.sort()
    return E


def save_edges(adj, filepath, V, E, meta, head=True):
    """
    统一写出口（唯一标准格式）。
    默认 head=True → 文件头部写 # V={N} E={M}（walk 引擎兼容：求解工具接受）；
    head=False → 数据行纯 edgelist，元信息注释放文件尾部（strict 引擎兼容）。
    两档输出由调用方按目标引擎选择，杜绝双格式并存。
    """
    with open(filepath, 'w', encoding='utf-8', newline='\n') as f:
        if head:
            f.write(f"# V={V} E={E}\n")
            f.write(f"# meta: {meta}\n")
            f.write(f"# generated: {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
        for u in range(len(adj)):
            for v in sorted(adj[u]):
                if v > u:
                    f.write(f"{u} {v}\n")
        if not head:
            f.write(f"# V={V} E={E}\n")
            f.write(f"# meta: {meta}\n")
            f.write(f"# generated: {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
    return E


def finalize_adj(G, family, params, V=None, out=None, head=True):
    """
    任意生成结果 → 标准邻接表 + 统一头行 + edgelist 写出。

    P0-1: 统一头行 # V={N} E={M}（export_edges 旧格式一律废弃）
    P0-3: 元组/字符串节点 → 0-based 整数重标号
    1. 节点重标号（grid_2d (row,col)/grid_3d/GraphML 字符串 id）
    2. 自环/重边清除（configuration_model 等）
    3. 孤立点保留：V=len(nodes)（非 max_edge+1 推断）
    4. 边排序 u<v 保证确定性
    5. 头行 # V={V} E={M}
    """
    if isinstance(G, list):
        adj = G
        n = len(adj)
    else:
        adj, n = adj_from_nx(G)
    if V is not None:
        n = V
        while len(adj) < n:
            adj.append(set())
    E = edges_from_adj(adj)
    m = len(E)
    if out is not None:
        save_edges(adj, out, n, m, f"{family} {params}", head=head)
    return adj, n, m


# ────────────────────────────────────────────────────────────────
# 大规模流式路径（性能改造：1e8 节点 1-2 分钟 + ≤4GB）
# 原则：边生一批写一批，不实体化全量边列表/邻接表；
#       随机族复刻 networkx 同 seed 同 RNG 序列（同输出边集）；
#       确定性族按公式直接流式；取消回调 cancel() 每块检查（关窗协作取消）。
# ────────────────────────────────────────────────────────────────
STREAM_N = 200_000      # 节点数超此 → 流式
STREAM_E = 5_000_000    # 预估边数超此 → 流式
STREAM_CHUNK = 1 << 16  # 写缓冲 65536 行/块


def _needs_stream(family, params):
    N = params.get('N', 0) or params.get('n', 0)
    E = _est_edges(family, params)
    # 结构图族（2026-08-17）：Torus/Hypercube 无N参数，用 rows*cols / q 判定
    if family in ('Torus', 'Torus-36'):
        rows = params.get('rows', 1000 if family == 'Torus-36' else 10)
        cols = params.get('cols', 1000 if family == 'Torus-36' else 10)
        if rows * cols > STREAM_N or E > STREAM_E:
            return True
    if family in ('Hypercube', 'Hypercube-Q20'):
        q = params.get('q', 20 if family == 'Hypercube-Q20' else 6)
        if q >= 17 or E > STREAM_E:  # 2^17=131072 接近STREAM_N；Q20=1M必流式
            return True
    return N > STREAM_N or E > STREAM_E


def _stream_gnp_edges(N, p, seed):
    """复刻 nx.fast_gnp_random_graph 几何跳跃，yield (u,v) u<v 同序"""
    rng = random.Random(seed)
    lp = math.log(1.0 - p)
    v = 1
    w = -1
    while v < N:
        lr = math.log(1.0 - rng.random())
        w = w + 1 + int(lr / lp)
        while w >= v and v < N:
            w = w - v
            v = v + 1
        if v < N:
            yield (w, v)  # w<v


def _stream_gnm_edges(N, M, seed):
    """复刻 nx.gnm_random_graph choice 序列；range 代替 list(0,N) 省内存"""
    rng = random.Random(seed)
    nlist = range(N)
    seen = set()
    cnt = 0
    while cnt < M:
        u = rng.choice(nlist)
        v = rng.choice(nlist)
        if u == v:
            continue
        a, b = (u, v) if u < v else (v, u)
        if (a, b) in seen:
            continue
        seen.add((a, b))
        yield (a, b)
        cnt += 1


def _stream_ba_edges(N, m, seed):
    """复刻 nx.barabasi_albert_graph repeated_nodes 蓄水池 + _random_subset"""
    rng = random.Random(seed)
    # 初始 star_graph(m)：节点0..m，边 (0,i) i=1..m；deg(0)=m, deg(i)=1
    repeated = [0] * m                  # deg(0)=m
    repeated.extend(range(1, m + 1))    # deg(1..m)=1
    for i in range(1, m + 1):
        yield (0, i)
    source = m + 1
    while source < N:
        targets = set()
        while len(targets) < m:
            targets.add(rng.choice(repeated))
        for t in targets:
            yield (source, t) if source < t else (t, source)
        repeated.extend(targets)
        repeated.extend([source] * m)
        source += 1


def _stream_cycle_edges(N):
    for i in range(N - 1):
        yield (i, i + 1)
    if N > 2:
        yield (0, N - 1)


def _stream_path_edges(N):
    for i in range(N - 1):
        yield (i, i + 1)


def _stream_star_edges(N):
    for i in range(1, N):
        yield (0, i)


def _stream_wheel_edges(N):
    # families 语义：Wheel 参数 N → nx.wheel_graph(N-1)（N-1 节点：中心 0 + 环 1..N-2）
    # 环 n=N-1 节点：中心 0 连 1..n-1，环 (i,i+1) + 闭环；E=2n-2=2(N-1)-2
    n = N - 1
    if n < 3:
        return
    for i in range(1, n):
        yield (0, i)
    for i in range(1, n - 1):
        yield (i, i + 1)
    yield (1, n - 1)


def _stream_lollipop_edges(N, ksize):
    for i in range(ksize):
        for j in range(i + 1, ksize):
            yield (i, j)
    if N > ksize:
        yield (ksize - 1, ksize)
        prev = ksize
        for s in range(N - ksize - 1):
            cur = ksize + 1 + s
            yield (prev, cur)
            prev = cur


def _stream_barbell_edges(N, ksize):
    for i in range(ksize):
        for j in range(i + 1, ksize):
            yield (i, j)
            yield (ksize + i, ksize + j)
    if N > 2 * ksize:
        prev = 0
        for s in range(N - 2 * ksize):
            cur = 2 * ksize + s
            yield (prev, cur)
            prev = cur
        yield (min(prev, ksize), max(prev, ksize))


def _stream_edges(family, params):
    """返回边迭代器或 None（不支持流式）"""
    N = params.get('N', 0) or params.get('n', 0)
    fam = family
    if fam in ('ER随机图 gnp', 'ER-p2e-5', 'ER-p1e-5'):
        p = params.get('p', 2e-5) if fam == 'ER随机图 gnp' else (2e-5 if fam == 'ER-p2e-5' else 1e-5)
        return _stream_gnp_edges(N, p, params.get('seed', 42))
    if fam == 'ER随机图 gnm':
        return _stream_gnm_edges(N, params.get('M', 200), params.get('seed', 42))
    if fam == 'BA无标度':
        return _stream_ba_edges(N, params.get('m', 3), params.get('seed', 42))
    if fam == 'BA-m3':
        return _stream_ba_edges(N, 3, params.get('seed', 42))
    if fam == 'BA-m10':
        return _stream_ba_edges(N, 10, params.get('seed', 42))
    if fam in ('环图', 'Cycle', 'Cycle-1M'):
        return _stream_cycle_edges(N)
    if fam in ('Path', 'Path-36'):
        return _stream_path_edges(N)
    if fam in ('星图', 'Star-36'):
        return _stream_star_edges(N)
    if fam in ('轮图', 'Wheel', 'Wheel-36'):
        return _stream_wheel_edges(N)
    if fam in ('Lollipop', 'Lollipop-36'):
        ksize = 1000 if fam == 'Lollipop-36' else params.get('ksize', 10)
        return _stream_lollipop_edges(N, ksize)
    if fam in ('Barbell', 'Barbell-36'):
        ksize = 1000 if fam == 'Barbell-36' else params.get('ksize', 10)
        return _stream_barbell_edges(N, ksize)
    return None


# ────────────────────────────────────────────────────────────────
# v0.2 集成：Cython 快速路径（gen_core.pyd，2026-08-17 批准集成）
# 大N（_needs_stream 触发后）自动走 gen_core.pyd；族不支持/异常/无pyd → 回退 Python 流式
# 正确性契约：gen_core MT19937 复刻 CPython random → 同 seed 与 networkx 逐边一致（13项已验证）
# Barbell 族 excluded：families 是变体结构（双bell相邻+桥从0出发），gen_core 是标准 nx.barbell_graph，
# 语义不同 → 永远回退原逻辑。
# ────────────────────────────────────────────────────────────────
_CYTHON_FAMILIES = frozenset([
    'ER随机图 gnp', 'ER-p2e-5', 'ER-p1e-5',       # gnp
    'ER随机图 gnm',                                 # gnm
    'BA无标度', 'BA-m3', 'BA-m10',                 # BA
    '环图', 'Cycle', 'Cycle-1M',                   # cycle
    'Path', 'Path-36',                              # path
    '星图', 'Star-36',                              # star
    '轮图', 'Wheel', 'Wheel-36',                    # wheel
    'Lollipop', 'Lollipop-36',                      # lollipop
    # 随机正则（2026-08-18 扩容：Cython 配置模型，N·d 上限已按 MAX_EDGES 统一，REGULAR_ND 常量已删除）
    '随机正则', 'Regular-d4', 'Regular-d6',
    # 结构图族（2026-08-17 Cython快路径扩展）
    'Ladder', 'Ladder-36',                          # ladder
    'Prism', 'Prism-36',                            # prism
    'Mobius', 'Mobius-36',                          # mobius
    'GenPetersen k=2', 'GenPetersen k=3',           # genpetersen（36族对应）
    'GenPetersen-k2-36', 'GenPetersen-k3-36',
    'Torus', 'Torus-36',                            # torus（rows/cols）
    'Hypercube', 'Hypercube-Q20',                   # hypercube（q）
])


def _cython_stream(family, params, out, head=True, cancel=None):
    """Cython 快速路径：支持族大N直接调 gen_core.pyd 写边文件。返回 (N, E) 或 None（回退原逻辑）。

    - import gen_core 失败（无pyd/坏pyd）→ None → 回退 Python 流式（GUI 不崩）
    - cancel 提供时 → None（原逻辑支持协作取消，Cython 不支持，保守回退）
    - 任何异常 → None → 回退原逻辑（不掩盖错误，由原路径的异常处理接管）
    """
    if cancel is not None:
        return None
    if family not in _CYTHON_FAMILIES:
        return None
    try:
        import gen_core
    except Exception:
        return None
    N = params.get('N', 0) or params.get('n', 0)
    # 结构图族（2026-08-17）：Torus/Hypercube 无N参数（rows/cols/q），跳过N<2检查并算真实N
    noN_fams = ('Torus', 'Torus-36', 'Hypercube', 'Hypercube-Q20')
    if family in noN_fams:
        if family in ('Torus', 'Torus-36'):
            rows = params.get('rows', 1000 if family == 'Torus-36' else 10)
            cols = params.get('cols', 1000 if family == 'Torus-36' else 10)
            N = rows * cols
        else:
            q = params.get('q', 20 if family == 'Hypercube-Q20' else 6)
            N = 1 << q
    elif N < 2:
        return None
    seed = params.get('seed', 42)
    # 修复 2026-08-17：gen_core.EdgeWriter 用 C fopen（Windows ANSI/GBK 接口），
    # 中文路径的 UTF-8 字节被按 GBK 解释成乱码文件名 → 正名 tmp 不存在 → os.replace WinError 2。
    # tmp 改用英文临时路径，最终经 Python 宽字符 API（shutil.move，跨卷+中文目标）落到中文目标名。
    # 2026-08-17 补充：os.replace 跨卷 WinError 17（tmp在C盘/目标是D盘）→ 改 shutil.move（copy+delete）。
    tmp = os.path.join(tempfile.gettempdir(),
                       f'ys_gen_{os.getpid()}_{time.time_ns()}.tmp')
    try:
        if family in ('ER随机图 gnp', 'ER-p2e-5', 'ER-p1e-5'):
            p = params.get('p', 2e-5) if family == 'ER随机图 gnp' else (2e-5 if family == 'ER-p2e-5' else 1e-5)
            e = gen_core.gnp_to_file(tmp, N, p, seed)
        elif family == 'ER随机图 gnm':
            e = gen_core.gnm_to_file(tmp, N, params.get('M', 200), seed)
        elif family in ('BA无标度', 'BA-m3', 'BA-m10'):
            m = params.get('m', 3) if family == 'BA无标度' else (3 if family == 'BA-m3' else 10)
            e = gen_core.ba_to_file(tmp, N, m, seed)
        elif family in ('环图', 'Cycle', 'Cycle-1M'):
            e = gen_core.cycle_to_file(tmp, N)
        elif family in ('Path', 'Path-36'):
            e = gen_core.path_to_file(tmp, N)
        elif family in ('星图', 'Star-36'):
            e = gen_core.star_to_file(tmp, N)
        elif family in ('轮图', 'Wheel', 'Wheel-36'):
            e = gen_core.wheel_to_file(tmp, N)
        elif family in ('Lollipop', 'Lollipop-36'):
            ksize = 1000 if family == 'Lollipop-36' else params.get('ksize', 10)
            e = gen_core.lollipop_to_file(tmp, N, ksize)
        elif family in ('Ladder', 'Ladder-36'):
            e = gen_core.ladder_to_file(tmp, N)
        elif family in ('Prism', 'Prism-36'):
            e = gen_core.prism_to_file(tmp, N)
        elif family in ('Mobius', 'Mobius-36'):
            e = gen_core.mobius_to_file(tmp, N)
        elif family in ('GenPetersen k=2', 'GenPetersen-k2-36'):
            e = gen_core.genpetersen_to_file(tmp, N, 2)
        elif family in ('GenPetersen k=3', 'GenPetersen-k3-36'):
            e = gen_core.genpetersen_to_file(tmp, N, 3)
        elif family in ('Torus', 'Torus-36'):
            rows = params.get('rows', 1000 if family == 'Torus-36' else 10)
            cols = params.get('cols', 1000 if family == 'Torus-36' else 10)
            e = gen_core.torus_to_file(tmp, rows, cols)
        elif family == '随机正则':
            e = gen_core.random_regular_to_file(tmp, N, params.get('d', 4), seed)
        elif family == 'Regular-d4':
            e = gen_core.random_regular_to_file(tmp, N, 4, seed)
        elif family == 'Regular-d6':
            e = gen_core.random_regular_to_file(tmp, N, 6, seed)
        elif family in ('Hypercube', 'Hypercube-Q20'):
            q = params.get('q', 20 if family == 'Hypercube-Q20' else 6)
            e = gen_core.hypercube_to_file(tmp, q)
        else:
            return None
    except Exception:
        return None  # 回退原逻辑
    # 组装统一头/尾注（与原流式路径逐字节一致）
    meta = f"# meta: {family} {params}"
    gen = f"# generated: {time.strftime('%Y-%m-%d %H:%M:%S')}"
    if head:
        with open(out, 'w', encoding='utf-8', newline='\n') as f:
            f.write(f'# V={N} E={e}\n{meta}\n{gen}\n')
        with open(tmp, 'r', encoding='utf-8') as fsrc, open(out, 'a', encoding='utf-8', newline='\n') as fdst:
            shutil.copyfileobj(fsrc, fdst)
        os.remove(tmp)
    else:
        shutil.move(tmp, out)
        # P2-1修复(2026-08-17)：tmp尾已有\n，直接接尾注（无空行），
        # 尾注顺序与 save_edges 统一：V=E → meta → generated
        with open(out, 'rb') as f:
            f.seek(-1, 2)
            last = f.read(1).decode('utf-8', errors='replace')
        with open(out, 'a', encoding='utf-8', newline='\n') as f:
            if last != '\n':
                f.write('\n')
            f.write(f'# V={N} E={e}\n{meta}\n{gen}\n')
    return N, e


def _stream_generate(family, params, out, head=True, cancel=None):
    """
    流式生成：边生一批写一批到临时文件，E 已知后组装（head=True 头前/False 尾注）。
    返回 (V, E)；不支持流式返回 None。
    v0.2 集成：支持族大N自动走 gen_core.pyd（Cython 快速路径），失败/不支持回退 Python 流式。
    """
    # Cython 快速路径优先（大N自动走 gen_core.pyd）
    cy = _cython_stream(family, params, out, head=head, cancel=cancel)
    if cy is not None:
        return cy
    # 回退：原 Python 流式（含协作取消）
    it = _stream_edges(family, params)
    if it is None:
        return None
    N = params.get('N', 0) or params.get('n', 0)
    tmp = out + '.tmp'
    e = 0
    buf = []
    with open(tmp, 'w', encoding='utf-8', newline='\n') as f:
        for u, v in it:
            buf.append(f'{u} {v}')
            e += 1
            if len(buf) >= STREAM_CHUNK:
                f.write('\n'.join(buf) + '\n')
                buf = []
                if cancel is not None and cancel():
                    raise GeneratorExit('用户取消')
        if buf:
            f.write('\n'.join(buf) + '\n')
    meta = f"# meta: {family} {params}"
    gen = f"# generated: {time.strftime('%Y-%m-%d %H:%M:%S')}"
    if head:
        with open(out, 'w', encoding='utf-8', newline='\n') as f:
            f.write(f'# V={N} E={e}\n{meta}\n{gen}\n')
        with open(tmp, 'r', encoding='utf-8') as fsrc, open(out, 'a', encoding='utf-8', newline='\n') as fdst:
            shutil.copyfileobj(fsrc, fdst)
        os.remove(tmp)
    else:
        shutil.move(tmp, out)
        # P2-1修复(2026-08-17)：tmp尾已有\n，直接接尾注（无空行），
        # 尾注顺序与 save_edges 统一：V=E → meta → generated
        with open(out, 'rb') as f:
            f.seek(-1, 2)
            last = f.read(1).decode('utf-8', errors='replace')
        with open(out, 'a', encoding='utf-8', newline='\n') as f:
            if last != '\n':
                f.write('\n')
            f.write(f'# V={N} E={e}\n{meta}\n{gen}\n')
    return N, e

def _est_edges(family, params):
    """预估边数（防呆用）"""
    N = params.get('N', 0) or params.get('n', 0)
    if family == 'ER随机图 gnp':
        return params.get('p', 0) * N * (N - 1) // 2
    if family == 'ER随机图 gnm':
        return params.get('M', 0)
    if family == 'BA无标度':
        m = params.get('m', 0)
        return N * m - m * (m + 1) // 2
    if family == '配置模型':
        deg = params.get('deg_list', None)
        # P1-1修复(2026-08-17)：deg_list 默认 'auto(幂律)' 为字符串（自动生成标记），
        # 非列表时不可 sum()（TypeError）→ 回退保守估计 N*3
        if isinstance(deg, (list, tuple)):
            return sum(deg) // 2
        return N * 3
    if family == '随机几何图':
        return int(N * N * params.get('r', 0.15))
    if family == '随机正则':
        return N * params.get('d', 4) // 2
    # P1-1/P2-3修复(2026-08-18)：Regular-d4/d6 补估计（原来返回1 → timeout_for 超时分档失效）
    if family == 'Regular-d4':
        return N * 4 // 2
    if family == 'Regular-d6':
        return N * 6 // 2
    if family == 'Watts-Strogatz':
        return N * params.get('k', 4) // 2
    if family == 'Newman-Watts':
        return int(N * params.get('k', 4) / 2 * (1 + params.get('p', 0.1)))
    if family == '完全图 K_n':
        return N * (N - 1) // 2
    if family == '环图':
        return N
    if family == '网格2D':
        return 2 * params.get('rows', 10) * params.get('cols', 10)
    if family == '网格3D':
        return 3 * params.get('d1', 4) * params.get('d2', 4) * params.get('d3', 4)
    if family in ('树/随机树', '星图', 'Path'):
        return N - 1
    if family == '二部图':
        return params.get('n1', 10) * params.get('n2', 10) * params.get('p', 0.5)
    if family == '轮图':
        return 2 * (N - 1)
    if family == '骑士图':
        return 4 * params.get('R', 8) * params.get('C', 8)
    if family == '友谊图(风车)':
        return 3 * params.get('m', 5)
    if family in ('皇冠图', 'Cycle'):
        return N
    if family == '莫比乌斯梯':
        return 3 * N // 2
    if family in ('Mobius', 'GenPetersen k=2', 'GenPetersen k=3'):
        return 2 * N
    if family == 'Wheel':
        return 2 * (N - 1)
    if family == 'Ladder':
        return 3 * N // 2
    if family == 'Prism':
        return 2 * N
    if family == 'Lollipop':
        ksize = params.get('ksize', 10)
        return ksize * (ksize - 1) // 2 + (N - ksize)
    if family == 'Barbell':
        ksize = params.get('ksize', 10)
        return ksize * (ksize - 1) + (N - 2 * ksize)
    if family == 'Torus':
        return 2 * params.get('rows', 10) * params.get('cols', 10)
    if family == 'Hypercube':
        q = params.get('q', 6)
        return q * (1 << (q - 1))
    # P2-2: 36图族大N case（超时分档（gui.timeout_for）依赖 _est_edges 识别）
    if family == 'Hypercube-Q20':
        return 20 * (1 << 19)  # 10,485,760
    if family == 'Grid-1000x1000':
        return 2 * 1000 * 999  # 1,998,000
    if family == 'Torus-36':
        return 2 * 1000 * 1000  # 2,000,000
    if family == 'K1000-complete':
        return 499500
    if family == 'K500_500-bipartite':
        return 250000
    if family == 'Cycle-1M':
        return params.get('N', 1_000_000)
    if family in ('Lollipop-36', 'Barbell-36'):
        N = params.get('N', 1000)
        if family == 'Lollipop-36':
            return 1000 * 999 // 2 + (N - 1000)
        return 1000 * 999 + (N - 2000)
    return 1


def validate_params(family, params):
    """
    防呆校验。返回 (ok, error_msg, need_confirm)。
    need_confirm=True → GUI 需二次确认对话框（P0-2 稠密图）。
    """
    N = params.get('N', 0) or params.get('n', 0)
    n1 = params.get('n1', 0)
    n2 = params.get('n2', 0)
    p = params.get('p', 0)
    d = params.get('d', 0)
    m = params.get('m', 0)
    k = params.get('k', 0)

    intN_fams = ('ER随机图 gnp', 'ER随机图 gnm', 'BA无标度', '配置模型',
                 '随机几何图', '随机正则', 'Regular-d4', 'Regular-d6',
                 'Watts-Strogatz', 'Newman-Watts',
                 '完全图 K_n', '环图', '树/随机树', '轮图', '星图', 'Path',
                 'Cycle', 'Wheel', 'Ladder', 'Prism', 'Mobius',
                 'GenPetersen k=2', 'GenPetersen k=3')
    if family in intN_fams and N < 2:
        return False, f"节点数N至少为2（当前{N}）", False

    if family == 'ER随机图 gnp':
        E = p * N * (N - 1) // 2
        if p <= 0 or p >= 1:
            return False, f"概率p必须在(0,1)开区间（当前{p}）", False
        if E > MAX_EDGES:
            return False, f"预估边数E={E:.0f} > {MAX_EDGES}（内存保护上限），请减小N或p", False
        if N > MAX_N:
            return False, f"N={N} > {MAX_N}（实跑验证上限），超出已验证范围", False
        if N * p > ER_SPARSE_NP:
            return False, f"N·p={N * p:.0f} > {ER_SPARSE_NP}（稀疏判据），建议减小N或改用gnm", False
        # P2-3: 原 DENSE_P 断言（p≥1e-4 且 N>1e5 必拦）不成立——N=2e5,p=1e-4→E=2e6 安全
        # 却被拦。按 §6.1 三条件联合（E≤5e7/N≤1e6/N·p≤5e5），前三条已覆盖，删除错误断言行。
        return True, "", False

    if family == 'ER随机图 gnm':
        M = params.get('M', 0)
        if M < 0:
            return False, f"边数M不能为负（当前{M}）", False
        maxM = N * (N - 1) // 2
        if M > maxM:
            return False, f"M={M} 超过最大可能边数 {maxM}", False
        if M > MAX_EDGES:
            return False, f"M={M} > {MAX_EDGES}（内存保护上限）", False
        return True, "", False

    if family == 'BA无标度':
        if m < 1 or m >= N:
            return False, f"连接数M必须在 [1, {N - 1}] 范围内（当前{m}）", False
        return True, "", False

    if family == '随机几何图':
        r = params.get('r', 0.15)
        if r <= 0:
            return False, f"半径r必须>0（当前{r}）", False
        if N * N * r > MAX_EDGES:
            return False, f"预估边数≈{N * N * r:.0f} > {MAX_EDGES}（内存保护上限），请减小N或r", False
        return True, "", False

    if family == '随机正则':
        if d < 0:
            return False, f"度数d不能为负（当前{d}）", False
        if d >= N:
            return False, f"度数d必须 < N（当前d={d}, N={N}）", False
        if N * d % 2 != 0:
            return False, f"N·d={N * d} 必须为偶数（正则图条件）", False
        # 2026-08-18 扩容：REGULAR_ND(2e7) 硬拦删除，改按 MAX_EDGES 统一（N·d/2 为预估边数）
        # 1000万 d=3 → 3000万stub ≤ 1e8 ✓（gen_core 配置模型 stub 数组内存可控）
        if N * d // 2 > MAX_EDGES:
            return False, f"预估边数={N * d // 2} > {MAX_EDGES}（内存保护上限），请减小N或d", False
        return True, "", False

    # P1-1修复(2026-08-18)：Regular-d4/d6 补 MAX_EDGES 统一防呆（评审反馈：
    # 两族已接入 gen_core C 快路径但无上限拦截 → 超限=GB级分配+界面冻结，失败模式恶化）
    if family in ('Regular-d4', 'Regular-d6'):
        dd = 4 if family == 'Regular-d4' else 6
        if N * dd // 2 > MAX_EDGES:
            return False, f"预估边数={N * dd // 2} > {MAX_EDGES}（内存保护上限），请减小N", False
        return True, "", False

    if family in ('Watts-Strogatz', 'Newman-Watts'):
        if k <= 0:
            return False, f"邻居数k必须>0（当前{k}）", False
        if k >= N:
            return False, f"邻居数k必须<N（当前k={k}, N={N}）", False
        if family == 'Watts-Strogatz' and k % 2 != 0:
            return False, f"Watts-Strogatz 的 k 必须为偶数（当前{k}）", False
        if p < 0 or p > 1:
            return False, f"重连概率p必须在[0,1]（当前{p}）", False
        return True, "", False

    if family == '完全图 K_n':
        E = N * (N - 1) // 2
        if E > MAX_EDGES:
            return False, f"E={E} > {MAX_EDGES}（内存保护上限）", False
        if N > K_SPLIT:
            return True, "", True
        return True, "", False

    if family == 'K1000-complete':
        if params.get('N') is not None and N != 1000:
            return False, f"K1000-complete 固定 N=1000（当前{N}）", False
        return True, "", False

    if family in ('Hypercube-Q20',):
        if params.get('q') is not None and params.get('q') != 20:
            return False, f"Hypercube-Q20 固定 q=20（当前{params.get('q')}）", False
        return True, "", False

    if family in ('Grid-1000x1000', 'Torus-36'):
        return True, "", False

    if family == '网格3D':
        d1, d2, d3 = params.get('d1', 4), params.get('d2', 4), params.get('d3', 4)
        if 3 * d1 * d2 * d3 > MAX_EDGES:
            return False, f"E≈{3 * d1 * d2 * d3} > {MAX_EDGES}（内存保护），请减小维度", False
        return True, "", False

    if family in ('网格2D', 'Torus'):
        rows, cols = params.get('rows', 10), params.get('cols', 10)
        if 2 * rows * cols > MAX_EDGES:
            return False, f"E≈{2 * rows * cols} > {MAX_EDGES}（内存保护），请减小行列", False
        return True, "", False

    if family == '二部图':
        if n1 * n2 * p > MAX_EDGES:
            return False, f"预估边数≈{n1 * n2 * p:.0f} > {MAX_EDGES}（内存保护），请减小n1/n2/p", False
        return True, "", False

    if family == '骑士图':
        R, C = params.get('R', 8), params.get('C', 8)
        if 4 * R * C > MAX_EDGES:
            return False, f"预估边数≈{4 * R * C} > {MAX_EDGES}（内存保护），请减小棋盘", False
        return True, "", False

    if family == '友谊图(风车)':
        if params.get('m', 5) < 1:
            return False, f"三角形组数m必须≥1（当前{params.get('m')}）", False
        return True, "", False

    if family in ('皇冠图', '莫比乌斯梯', 'Ladder', 'Prism', 'Mobius',
                  'GenPetersen k=2', 'GenPetersen k=3'):
        if N % 2 != 0:
            return False, f"{family} 需要偶数个节点（当前N={N}为奇数）", False
        return True, "", False

    if family == 'Cycle' and N < 2:
        return False, f"节点数N至少为2（当前{N}）", False

    if family == 'Hypercube':
        q = params.get('q', 6)
        if q * (1 << (q - 1)) > MAX_EDGES:
            return False, f"E≈{q * (1 << (q - 1))} > {MAX_EDGES}（内存保护），请减小q", False
        return True, "", False

    return True, "", False


# ────────────────────────────────────────────────────────────────
# 图族工厂
# ────────────────────────────────────────────────────────────────
def _gnp(N, p, seed):
    return nx.fast_gnp_random_graph(N, p, seed=seed)


def _gnm(N, M, seed):
    return nx.gnm_random_graph(N, M, seed=seed)


def _ba(N, m, seed):
    return nx.barabasi_albert_graph(N, m, seed=seed)


def _config(N, seed, deg_list=None):
    # P1-1修复(2026-08-17)：deg_list 默认 'auto(幂律)' 是字符串标记（非None），
    # 旧代码只判 None → 字符串直接进 nx.configuration_model 崩溃；
    # 字符串/None 都视为自动生成幂律度序列，仅 list/tuple 为真实度序列
    if not isinstance(deg_list, (list, tuple)):
        rng = random.Random(seed)
        # 温和幂律 + 小截断（防自环/重边暴雨，产简单图友好）
        degs = []
        for _ in range(N):
            u = rng.random()
            d = int(1 / (1 - u) ** (1 / 3.5))  # gamma=3.5 更温和
            degs.append(max(2, min(d, 8)))
        if sum(degs) % 2:
            degs[0] += 1
        deg_list = degs
    G = nx.configuration_model(deg_list, seed=seed)
    G = nx.Graph(G)
    G.remove_edges_from(nx.selfloop_edges(G))
    return G


def _random_geometric(N, r, seed):
    return nx.random_geometric_graph(N, r, seed=seed)


def _random_regular(N, d, seed):
    return nx.random_regular_graph(d, N, seed=seed)


def _ws(N, k, p, seed):
    return nx.watts_strogatz_graph(N, k, p, seed=seed)


def _nw(N, k, p, seed):
    return nx.newman_watts_strogatz_graph(N, k, p, seed=seed)


def _knight(R, C):
    G = nx.Graph()
    G.add_nodes_from(range(R * C))
    moves = ((2, 1), (2, -1), (-2, 1), (-2, -1), (1, 2), (1, -2), (-1, 2), (-1, -2))
    for r in range(R):
        base = r * C
        for c in range(C):
            u = base + c
            for dr, dc in moves:
                nr, nc = r + dr, c + dc
                if 0 <= nr < R and 0 <= nc < C:
                    v = nr * C + nc
                    if u < v:
                        G.add_edge(u, v)
    return G


def _friendship(m):
    G = nx.Graph()
    G.add_node(0)
    for i in range(m):
        u, v = 2 * i + 1, 2 * i + 2
        G.add_edges_from([(0, u), (0, v), (u, v)])
    return G


def _crown(n):
    G = nx.cycle_graph(n // 2)
    for i in range(n // 2):
        G.add_edge(i, n // 2 + i)
    return G


def _mobius(n):
    G = nx.cycle_graph(n)
    for i in range(n // 2):
        G.add_edge(i, i + n // 2)
    return G


def _wheel(n):
    return nx.wheel_graph(n - 1)


def _star(n):
    return nx.star_graph(n - 1)


def _path(n):
    return nx.path_graph(n)


def _lollipop(N, ksize):
    m = N - ksize
    G = nx.Graph()
    for i in range(ksize):
        for j in range(i + 1, ksize):
            G.add_edge(i, j)
    G.add_edge(ksize - 1, ksize)
    prev = ksize
    for s in range(m - 1):
        cur = ksize + 1 + s
        G.add_edge(prev, cur)
        prev = cur
    return G


def _barbell(N, ksize):
    m = N - 2 * ksize
    G = nx.Graph()
    for i in range(ksize):
        for j in range(i + 1, ksize):
            G.add_edge(i, j)
            G.add_edge(ksize + i, ksize + j)
    prev = 0
    for s in range(m):
        cur = 2 * ksize + s
        G.add_edge(prev, cur)
        prev = cur
    G.add_edge(prev, ksize)
    return G


def _torus(rows, cols):
    return nx.grid_2d_graph(rows, cols, periodic=True)


def _hypercube(q):
    return nx.hypercube_graph(q)


def _balanced_tree(h):
    return nx.balanced_tree(2, h)


def _genpetersen(n, k=2):
    return nx.generalized_petersen_graph(n // 2, k)


# ────────────────────────────────────────────────────────────────
# FAMILY_FACTORY 表（38+ 图族）
# ────────────────────────────────────────────────────────────────
FAMILY_FACTORY = {
    # ── 随机类 ──
    'ER随机图 gnp': lambda **kw: _gnp(kw['N'], kw['p'], kw['seed']),
    'ER随机图 gnm': lambda **kw: _gnm(kw['N'], kw['M'], kw['seed']),
    'BA无标度': lambda **kw: _ba(kw['N'], kw['m'], kw['seed']),
    '配置模型': lambda **kw: _config(kw['N'], kw['seed'], kw.get('deg_list')),
    '随机几何图': lambda **kw: _random_geometric(kw['N'], kw['r'], kw['seed']),
    '随机正则': lambda **kw: _random_regular(kw['N'], kw['d'], kw['seed']),
    # ── 小世界类 ──
    'Watts-Strogatz': lambda **kw: _ws(kw['N'], kw['k'], kw['p'], kw['seed']),
    'Newman-Watts': lambda **kw: _nw(kw['N'], kw['k'], kw['p'], kw['seed']),
    # ── 规则类 ──
    '完全图 K_n': lambda **kw: nx.complete_graph(kw['N']),
    '环图': lambda **kw: nx.cycle_graph(kw['N']),
    '网格2D': lambda **kw: nx.grid_2d_graph(kw['rows'], kw['cols']),
    '网格3D': lambda **kw: nx.grid_graph(dim=(kw['d1'], kw['d2'], kw['d3'])),
    '树/随机树': lambda **kw: nx.random_labeled_tree(kw['N'], seed=kw['seed']),
    '二部图': lambda **kw: nx.bipartite.random_graph(kw['n1'], kw['n2'], kw['p'], seed=kw['seed']),
    '轮图': lambda **kw: _wheel(kw['N']),
    # ── 特殊类 ──
    '骑士图': lambda **kw: _knight(kw['R'], kw['C']),
    '友谊图(风车)': lambda **kw: _friendship(kw['m']),
    '皇冠图': lambda **kw: _crown(kw['N']),
    '莫比乌斯梯': lambda **kw: _mobius(kw['N']),
    '星图': lambda **kw: _star(kw['N']),
    'Path': lambda **kw: _path(kw['N']),
    # ── 12结构图 ──
    'Cycle': lambda **kw: nx.cycle_graph(kw['N']),
    'Wheel': lambda **kw: _wheel(kw['N']),
    'Ladder': lambda **kw: nx.ladder_graph(kw['N'] // 2),
    'Prism': lambda **kw: nx.circular_ladder_graph(kw['N'] // 2),
    'Mobius': lambda **kw: _mobius(kw['N']),
    'GenPetersen k=2': lambda **kw: _genpetersen(kw['N'], 2),
    'GenPetersen k=3': lambda **kw: _genpetersen(kw['N'], 3),
    'Lollipop': lambda **kw: _lollipop(kw['N'], kw.get('ksize', 10)),
    'Barbell': lambda **kw: _barbell(kw['N'], kw.get('ksize', 10)),
    'Torus': lambda **kw: _torus(kw['rows'], kw['cols']),
    'Hypercube': lambda **kw: _hypercube(kw['q']),
    # ── 36图族其余族（参数化N，默认1e6语义由GUI调） ──
    'Grid-1000x1000': lambda **kw: nx.grid_2d_graph(1000, 1000),
    'Cycle-1M': lambda **kw: nx.cycle_graph(kw['N']),
    'Petersen': lambda **kw: nx.generalized_petersen_graph(kw['N'] // 2, 2),
    'SmallWorld-k4': lambda **kw: _ws(kw['N'], 4, 0.3, kw['seed']),
    'SmallWorld-k6': lambda **kw: _ws(kw['N'], 6, 0.3, kw['seed']),
    'BA-m3': lambda **kw: _ba(kw['N'], 3, kw['seed']),
    'BA-m10': lambda **kw: _ba(kw['N'], 10, kw['seed']),
    'Regular-d4': lambda **kw: _random_regular(kw['N'], 4, kw['seed']),
    'Regular-d6': lambda **kw: _random_regular(kw['N'], 6, kw['seed']),
    'ER-p2e-5': lambda **kw: _gnp(kw['N'], 2e-5, kw['seed']),
    'ER-p1e-5': lambda **kw: _gnp(kw['N'], 1e-5, kw['seed']),
    'K1000-complete': lambda **kw: nx.complete_graph(1000),
    'K500_500-bipartite': lambda **kw: nx.complete_bipartite_graph(500, 500),
    'BalancedTree': lambda **kw: _balanced_tree(kw.get('h', 3)),
    'Friendship': lambda **kw: _friendship(max(1, kw['N'] // 2)),
    'Crown': lambda **kw: _crown(kw['N']),
    'Lollipop-36': lambda **kw: _lollipop(kw['N'], 1000),
    'Barbell-36': lambda **kw: _barbell(kw['N'], 1000),
    'RandomTree': lambda **kw: nx.random_labeled_tree(kw['N'], seed=kw['seed']),
    'Hypercube-Q20': lambda **kw: _hypercube(20),
    'Mobius-36': lambda **kw: _mobius(kw['N']),
    'Prism-36': lambda **kw: nx.circular_ladder_graph(kw['N'] // 2),
    'Ladder-36': lambda **kw: nx.ladder_graph(kw['N'] // 2),
    'Torus-36': lambda **kw: _torus(1000, 1000),
    'GenPetersen-k2-36': lambda **kw: _genpetersen(kw['N'], 2),
    'GenPetersen-k3-36': lambda **kw: _genpetersen(kw['N'], 3),
    'Star-36': lambda **kw: _star(kw['N']),
    'Path-36': lambda **kw: _path(kw['N']),
    'Wheel-36': lambda **kw: _wheel(kw['N']),
}


# ────────────────────────────────────────────────────────────────
# PARAM_SPEC（每个图族的参数定义）
# 格式: [(param_name, label, default, type, validator), ...]
# ────────────────────────────────────────────────────────────────
def _int_v(name, minv=None, maxv=None, even=False):
    def v(raw, params):
        try:
            x = int(raw.strip())
        except ValueError:
            return False, f"{name}必须是整数"
        if minv is not None and x < minv:
            return False, f"{name}必须≥{minv}"
        if maxv is not None and x > maxv:
            return False, f"{name}必须≤{maxv}"
        if even and x % 2 != 0:
            return False, f"{name}必须为偶数"
        params[name] = x
        return True, ""
    return v


def _float_v(name, minv=None, maxv=None):
    def v(raw, params):
        try:
            x = float(raw.strip())
        except ValueError:
            return False, f"{name}必须是数字"
        if minv is not None and x < minv:
            return False, f"{name}必须≥{minv}"
        if maxv is not None and x > maxv:
            return False, f"{name}必须≤{maxv}"
        params[name] = x
        return True, ""
    return v


def _seed_v(raw, params):
    try:
        x = int(raw.strip())
    except ValueError:
        return False, "种子必须是整数"
    params['seed'] = x
    return True, ""


_SEED = [('seed', '种子', '42', _seed_v)]
_N = [('N', '节点数 N', '100', _int_v('N', 2))]

PARAM_SPEC = {
    'ER随机图 gnp': _N + [('p', '概率 p', '0.05', _float_v('p', 1e-9, 0.999999))] + _SEED,
    'ER随机图 gnm': _N + [('M', '边数 M', '200', _int_v('M', 1))] + _SEED,
    'BA无标度': _N + [('m', '连接数 M', '3', _int_v('m', 1))] + _SEED,
    '配置模型': _N + [('deg_list', '度序列', 'auto(幂律)', None)] + _SEED,
    '随机几何图': _N + [('r', '半径 r', '0.15', _float_v('r', 1e-6, 1.0))] + _SEED,
    '随机正则': _N + [('d', '度数 d', '4', _int_v('d', 1))] + _SEED,
    'Watts-Strogatz': _N + [('k', '邻居数 k(偶)', '4', _int_v('k', 2, even=True)),
                            ('p', '重连概率 p', '0.3', _float_v('p', 0, 1))] + _SEED,
    'Newman-Watts': _N + [('k', '邻居数 k', '4', _int_v('k', 1)),
                          ('p', '加成概率 p', '0.1', _float_v('p', 0, 1))] + _SEED,
    '完全图 K_n': _N,
    '环图': _N,
    '网格2D': [('rows', '行数 rows', '10', _int_v('rows', 1)),
               ('cols', '列数 cols', '10', _int_v('cols', 1))],
    '网格3D': [('d1', '维度 d1', '4', _int_v('d1', 1)),
               ('d2', '维度 d2', '4', _int_v('d2', 1)),
               ('d3', '维度 d3', '4', _int_v('d3', 1))],
    '树/随机树': _N + _SEED,
    '二部图': [('n1', '左侧 n1', '10', _int_v('n1', 1)),
               ('n2', '右侧 n2', '10', _int_v('n2', 1)),
               ('p', '概率 p', '0.5', _float_v('p', 0, 1))] + _SEED,
    '轮图': _N,
    '骑士图': [('R', '行数 R', '8', _int_v('R', 1)),
               ('C', '列数 C', '8', _int_v('C', 1))],
    '友谊图(风车)': [('m', '三角形组数 m', '5', _int_v('m', 1))],
    '皇冠图': _N,
    '莫比乌斯梯': _N,
    '星图': _N,
    'Path': _N,
    'Cycle': _N,
    'Wheel': _N,
    'Ladder': _N,
    'Prism': _N,
    'Mobius': _N,
    'GenPetersen k=2': _N,
    'GenPetersen k=3': _N,
    'Lollipop': _N + [('ksize', '团大小 K', '10', _int_v('ksize', 2))],
    'Barbell': _N + [('ksize', '团大小 K', '10', _int_v('ksize', 2))],
    'Torus': [('rows', '行数 rows', '10', _int_v('rows', 1)),
              ('cols', '列数 cols', '10', _int_v('cols', 1))],
    'Hypercube': [('q', '维度 q', '6', _int_v('q', 1, 25))],
    # ── 36图族其余族 ──
    'Grid-1000x1000': [],
    'Cycle-1M': _N,
    'Petersen': _N,
    'SmallWorld-k4': _N + _SEED,
    'SmallWorld-k6': _N + _SEED,
    'BA-m3': _N + _SEED,
    'BA-m10': _N + _SEED,
    'Regular-d4': _N + _SEED,
    'Regular-d6': _N + _SEED,
    'ER-p2e-5': _N + _SEED,
    'ER-p1e-5': _N + _SEED,
    'K1000-complete': [],
    'K500_500-bipartite': [],
    'BalancedTree': [('h', '层数 h', '3', _int_v('h', 1, 20))],
    'Friendship': _N,
    'Crown': _N,
    'Lollipop-36': _N,
    'Barbell-36': _N,
    'RandomTree': _N + _SEED,
    'Hypercube-Q20': [],
    'Mobius-36': _N,
    'Prism-36': _N,
    'Ladder-36': _N,
    'Torus-36': [],
    'GenPetersen-k2-36': _N,
    'GenPetersen-k3-36': _N,
    'Star-36': _N,
    'Path-36': _N,
    'Wheel-36': _N,
}


# ────────────────────────────────────────────────────────────────
# 生成主入口
# ────────────────────────────────────────────────────────────────
def generate(family, params, out=None, head=True):
    """
    按图族+参数生成图，返回 (adj, V, E)。
    - 先过 validate_params 防呆
    - 调用 FAMILY_FACTORY
    - finalize_adj 统一输出
    若 out 指定则写文件。

    P2-1: 空参调用 generate(fam, {}) 时按 PARAM_SPEC 默认值填充
    （默认值为字符串，经 validator 转 int/float，避免 factory KeyError）。
    """
    # P2-1: 缺失参数按 PARAM_SPEC 默认值填充（仅限有 validator 的参数：
    # validator 把字符串默认值转 int/float；validator=None 的参数如 deg_list
    # 交给 factory 的 kw.get() 默认兜底，避免字符串打进数值逻辑）
    filled = dict(params)
    spec = PARAM_SPEC.get(family, [])
    for pname, label, default, validator in spec:
        if pname not in filled and validator is not None:
            ok, msg = validator(str(default), filled)
            if not ok:
                raise ValueError(f"参数 {pname} 默认值无效: {msg}")
    params = filled

    ok, msg, need_confirm = validate_params(family, params)
    if not ok:
        raise ValueError(msg)

    # 性能改造：大N + out 指定 → 流式路径（边生一批写一批，不实体化邻接表）
    # 返回 (None, V, E)：调用方（GUI）对 None 做适配（大图跳过统计/保存走文件复制）
    if out is not None and _needs_stream(family, params):
        st = _stream_generate(family, params, out, head=head)
        if st is not None:
            return None, st[0], st[1]
        # 返回 None = 该族不支持流式，回落原路径

    factory = FAMILY_FACTORY.get(family)
    if factory is None:
        raise ValueError(f"未知图族: {family}")
    G = factory(**params)

    # 配置模型清洗后边数暴跌检测（P1-4）
    if family == '配置模型':
        est = _est_edges(family, params)
        before = est
        actual = G.number_of_edges() if hasattr(G, 'number_of_edges') else len(edges_from_adj(G))
        if before > 0 and actual < before * 0.30:
            raise ValueError(f"配置模型清洗后边数暴跌 {before}→{actual}（自环/重边过多），请换参数")

    adj, n, m = finalize_adj(G, family, params, out=out, head=head)
    return adj, n, m
