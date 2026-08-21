# -*- coding: utf-8 -*-
"""
structures.py — 12 结构图流式生成器（端口自 gen_structures.py，不改生成逻辑）

12 生成目标：Cycle/Path/Wheel/Ladder/Prism/Mobius/GenPetersen-k2/GenPetersen-k3/
            Lollipop/Barbell/Torus/Hypercube
11 个生成函数 + GenPetersen 双k变体 = 12 目标（缺任一=失职）

流式：边迭代器 yield，不建全网（大N省内存）。输出统一走 finalize_adj。
默认参数已改为小N档（P1-2）：N=100 / ksize=10 / k=2 / rows×cols=10×10 / q=6
（原 gen_structures.py 默认 N=10M/ksize=1000/q=23——搬入时改默认防爆）
"""
import os


def gen_cycle(N=100):
    """Cycle 环：N 个节点首尾相连。E=N"""
    def it():
        for i in range(N):
            yield i, (i + 1) % N
    return N, it


def gen_path(N=100):
    """Path 路径：N 个节点链。E=N-1"""
    def it():
        for i in range(N - 1):
            yield i, i + 1
    return N, it


def gen_wheel(N=100):
    """Wheel 轮：1 中心 + (N-1) 环。E=2(N-1)"""
    def it():
        for i in range(1, N):
            yield 0, i
        for i in range(1, N - 1):
            yield i, i + 1
        if N > 1:
            yield N - 1, 1
    return N, it


def gen_ladder(N=100):
    """Ladder 梯子：两列 + 横档。E=3N/2-2（N 偶）"""
    n = N // 2
    def it():
        for i in range(n):
            yield i, i + n
        for i in range(n - 1):
            yield i, i + 1
            yield i + n, i + n + 1
    return N, it


def gen_prism(N=100):
    """Prism 棱柱（circular ladder）：两环 + 横档。E=2N（N 偶）"""
    n = N // 2
    def it():
        for i in range(n):
            yield i, i + n
        for i in range(n):
            yield i, (i + 1) % n
            yield i + n, (i + 1) % n + n
    return N, it


def gen_mobius(N=100):
    """Mobius 莫比乌斯带：环 + 对径横档。E=3N/2"""
    def it():
        for i in range(N):
            yield i, (i + 1) % N
        half = N // 2
        for i in range(half):
            yield i, i + half
    return N, it


def gen_genpetersen(N=100, k=2):
    """GenPetersen 广义彼得森：外环 + 内step k + spoke。E=3N/2"""
    n = N // 2
    def it():
        for i in range(n):
            yield i, (i + 1) % n
            yield i + n, (i + k) % n + n
            yield i, i + n
    return N, it


def gen_lollipop(N=100, ksize=10):
    """Lollipop 棒棒糖：K团 + 路径。挂口桥边修复保留（10⁷教训）"""
    m = N - ksize
    def it():
        for i in range(ksize):
            for j in range(i + 1, ksize):
                yield i, j
        yield ksize - 1, ksize
        prev = ksize
        for s in range(m - 1):
            cur = ksize + 1 + s
            yield prev, cur
            prev = cur
    return N, it


def gen_barbell(N=100, ksize=10):
    """Barbell 杠铃：两K团 + 桥路径。桥range(m)修复保留"""
    m = N - 2 * ksize
    def it():
        for i in range(ksize):
            for j in range(i + 1, ksize):
                yield i, j
                yield ksize + i, ksize + j
        prev = 0
        for s in range(m):
            cur = 2 * ksize + s
            yield prev, cur
            prev = cur
        yield prev, ksize
    return N, it


def gen_torus(rows=10, cols=10):
    """Torus 环面网格（周期 2D）。E=2·rows·cols"""
    N = rows * cols
    def it():
        for r in range(rows):
            for c in range(cols):
                u = r * cols + c
                yield u, (r * cols + (c + 1) % cols)
                yield u, (((r + 1) % rows) * cols + c)
    return N, it


def gen_hypercube(q=6):
    """Hypercube 超立方体 Q_q：N=2^q。E=q·2^(q-1)"""
    N = 1 << q
    def it():
        for i in range(N):
            for b in range(q):
                if not (i >> b) & 1:
                    yield i, i | (1 << b)
    return N, it


# 12 生成目标表（缺任一=失职）
STRUCT_TARGETS = [
    ('Cycle', gen_cycle, {'N': 100}),
    ('Path', gen_path, {'N': 100}),
    ('Wheel', gen_wheel, {'N': 100}),
    ('Ladder', gen_ladder, {'N': 100}),
    ('Prism', gen_prism, {'N': 100}),
    ('Mobius', gen_mobius, {'N': 100}),
    ('GenPetersen k=2', gen_genpetersen, {'N': 100, 'k': 2}),
    ('GenPetersen k=3', gen_genpetersen, {'N': 100, 'k': 3}),
    ('Lollipop', gen_lollipop, {'N': 100, 'ksize': 10}),
    ('Barbell', gen_barbell, {'N': 100, 'ksize': 10}),
    ('Torus', gen_torus, {'rows': 10, 'cols': 10}),
    ('Hypercube', gen_hypercube, {'q': 6}),
]


def collect_stream(N, it):
    """收集流式边迭代器 → 排序边列表（去重、u<v），含孤立点保留。"""
    edgeset = set()
    max_node = -1
    for u, v in it():
        if u == v:
            continue
        if u > v:
            u, v = v, u
        edgeset.add((u, v))
        if u > max_node:
            max_node = u
        if v > max_node:
            max_node = v
    realN = max(N, max_node + 1)
    return sorted(edgeset), len(edgeset), realN


def generate_stream(struct_name, params):
    """
    按 12 结构图名生成边列表，返回 (edges, E, realN)。
    struct_name: STRUCT_TARGETS 中的名称。
    """
    for name, fn, defaults in STRUCT_TARGETS:
        if name == struct_name:
            kw = dict(defaults)
            for k, v in params.items():
                if k in kw:
                    kw[k] = v
            N, it = fn(**kw)
            return collect_stream(N, it)
    raise ValueError(f"未知结构图: {struct_name}")



def generate_stream_to_file(struct_name, params, filepath):
    """
    按 12 结构图名流式生成 → 直接写文件（不收集边列表/不建邻接表，零内存）。
    返回 (V, E)。文件格式：head=False（纯 edgelist + 尾部元信息，strict 引擎兼容）
    [2026-08-17 GUI修复] GUI 大N结构图（如 Prism 1e8）原 collect_stream+邻接表
    内存爆炸（14.7GB）→ 改此流式写文件（<1GB，耗时≈Cython命令行）。
    """
    import time as _t
    for name, fn, defaults in STRUCT_TARGETS:
        if name == struct_name:
            kw = dict(defaults)
            for k, v in params.items():
                if k in kw:
                    kw[k] = v
            N, it = fn(**kw)
            meta = f"{struct_name} {params}"
            E = 0
            with open(filepath, 'w', encoding='utf-8', newline='\n') as f:
                for u, v in it():
                    # 归一化 u<v（与 collect_stream 一致：wheel/mobius/torus/genpetersen
                    # 等生成器可能输出 u>v 边，旧路径 collect_stream 会交换，此处必须一致）
                    if u > v:
                        u, v = v, u
                    f.write(f"{u} {v}\n")
                    E += 1
                f.write(f"# V={N} E={E}\n")
                f.write(f"# meta: {meta}\n")
                f.write(f"# generated: {_t.strftime('%Y-%m-%d %H:%M:%S')}\n")
            return N, E
    raise ValueError(f"未知结构图: {struct_name}")
