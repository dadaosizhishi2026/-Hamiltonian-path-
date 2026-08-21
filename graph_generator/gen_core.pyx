# cython: language_level=3, boundscheck=False, wraparound=False, cdivision=True
# gen_core.pyx — 图生成器v0.2 高性能核心（Cython编译，2026设计决策）
# 复刻 Python random.Random 的 MT19937 序列 → 与 networkx 同seed 逐边一致
# 边生边写文件（C FILE* 缓冲），不实体化邻接表；BA 用 uint32 紧凑数组
"""高性能图生成核心：ER/BA/环/路径/星/轮/棒棒糖/杠铃 流式生成。

正确性契约：复刻 CPython random 的 MT19937 (init_by_array + genrand_uint32)，
因此同 seed 的随机序列与 networkx 完全一致 → 输出边集逐边一致。
内存：BA 1e8 节点 repeated 数组用 uint32 (2.4GB)，不建 Python list。
"""
import os
import time

from libc.stdio cimport FILE, fopen, fclose, fwrite, fprintf
from libc.stdlib cimport malloc, calloc, realloc, free

# ── MT19937 复刻 CPython random ─────────────────────────────
cdef unsigned long MT_N = 624
cdef unsigned long MT_M = 397
cdef unsigned long MT_MATRIX_A = 0x9908b0df
cdef unsigned long MT_UPPER_MASK = 0x80000000
cdef unsigned long MT_LOWER_MASK = 0x7fffffff

cdef class MT19937:
    cdef unsigned long mt[624]
    cdef int mti

    def __init__(self, unsigned long seed_val):
        self._seed(seed_val)

    cdef void _seed(self, unsigned long seed_val):
        """复刻 CPython random.seed(int) → init_by_array（内部含 init_genrand）"""
        cdef unsigned long key[2]
        cdef int key_len = 1
        key[0] = seed_val & 0xFFFFFFFF
        self._init_by_array(key, key_len)

    cdef void _init_by_array(self, unsigned long *init_key, int key_length):
        """精确复刻 CPython _randommodule.c init_by_array（含 init_genrand 填充）"""
        cdef int i = 1, j = 0, kk
        cdef int k = MT_N if MT_N > key_length else key_length
        # init_genrand(19650218)：完整填充 mt[0..623]
        self.mt[0] = 19650218
        for i in range(1, MT_N):
            self.mt[i] = (1812433253 * (self.mt[i-1] ^ (self.mt[i-1] >> 30)) + i) & 0xFFFFFFFF
        i = 1; j = 0
        # 第一轮混合：mt[i] = (mt[i] ^ ((mt[i-1] ^ (mt[i-1]>>30)) * 1664525)) + key[j] + j
        for kk in range(k):
            self.mt[i] = ((self.mt[i] ^ ((self.mt[i-1] ^ (self.mt[i-1] >> 30)) * 1664525)) + init_key[j] + j) & 0xFFFFFFFF
            i += 1; j += 1
            if i >= MT_N:
                self.mt[0] = self.mt[MT_N-1]; i = 1
            if j >= key_length:
                j = 0
        # 第二轮混合：mt[i] = (mt[i] ^ ((mt[i-1] ^ (mt[i-1]>>30)) * 1566083941)) - i
        for kk in range(MT_N - 1):
            self.mt[i] = ((self.mt[i] ^ ((self.mt[i-1] ^ (self.mt[i-1] >> 30)) * 1566083941)) - i) & 0xFFFFFFFF
            i += 1
            if i >= MT_N:
                self.mt[0] = self.mt[MT_N-1]; i = 1
        self.mt[0] = 0x80000000  # MSB=1 保证非零初始数组
        self.mti = MT_N

    cdef unsigned long _genrand(self):
        cdef unsigned long y
        cdef int kk
        cdef unsigned long mag01[2]
        mag01[0] = 0
        mag01[1] = MT_MATRIX_A
        if self.mti >= MT_N:
            for kk in range(MT_N - MT_M):
                y = (self.mt[kk] & MT_UPPER_MASK) | (self.mt[kk+1] & MT_LOWER_MASK)
                self.mt[kk] = self.mt[kk + MT_M] ^ (y >> 1) ^ mag01[y & 1]
            for kk in range(MT_N - MT_M, MT_N - 1):
                y = (self.mt[kk] & MT_UPPER_MASK) | (self.mt[kk+1] & MT_LOWER_MASK)
                self.mt[kk] = self.mt[kk + MT_M - MT_N] ^ (y >> 1) ^ mag01[y & 1]
            y = (self.mt[MT_N-1] & MT_UPPER_MASK) | (self.mt[0] & MT_LOWER_MASK)
            self.mt[MT_N-1] = self.mt[MT_M-1] ^ (y >> 1) ^ mag01[y & 1]
            self.mti = 0
        y = self.mt[self.mti]; self.mti += 1
        y ^= y >> 11
        y ^= (y << 7) & 0x9d2c5680
        y ^= (y << 15) & 0xefc60000
        y ^= y >> 18
        return y

    cdef double _random(self):
        """复刻 CPython random.random() 53位"""
        cdef unsigned long a = self._genrand() >> 5
        cdef unsigned long b = self._genrand() >> 6
        return (a * 67108864.0 + b) / 9007199254740992.0

    cdef unsigned long _randbelow(self, unsigned long n):
        """复刻 CPython _randbelow_with_getrandbits（k<=32 路径，全 C）"""
        cdef int k = 0
        cdef unsigned long t = n
        while t > 0:
            k += 1; t >>= 1
        if k >= 32:
            k = 32
        while True:
            r = self._genrand() >> (32 - k)
            if r < n:
                return r

# ── 输出缓冲 ────────────────────────────────────────────────
DEF CHUNK = 65536

cdef class EdgeWriter:
    cdef FILE *f
    cdef unsigned long count
    cdef char buf[CHUNK * 24]
    cdef int blen

    def __init__(self, str path):
        p = path.encode('utf-8')
        self.f = fopen(p, "wb")
        if self.f == NULL:
            raise IOError(f"cannot open {path}")
        self.count = 0
        self.blen = 0

    cdef void emit(self, unsigned long u, unsigned long v):
        cdef int n = 0
        cdef int i = 23
        cdef int i2 = 23
        cdef unsigned long x
        cdef char tmp[24]
        cdef char tmp2[24]
        # 手写整数→缓冲（避免 printf 开销）
        # 数字1（小者）写入 tmp[24-i_start .. 23]
        if u < v:
            x = u
        else:
            x = v
        while True:
            tmp[i] = <char>(48 + (x % 10)); i -= 1; x //= 10
            if x == 0:
                break
        i += 1
        n = 24 - i  # 数字1长度
        # 2026-08-17 修复（write-through BUG）：旧版只按数字1做缓冲检查，
        # 数字2复制前无检查 → blen 落 [CHUNK*24-m-1, CHUNK*24-2] 区间时数字2写穿 buf，
        # 未初始化垃圾字节入文件（1e6/1e7 大文件已实锤 bad_lines>0）。
        # 现在数字1/数字2各写一份到 tmp：数字1先拷、检查后数字2再拷，拷贝前统一检查。
        if self.blen + n + 2 >= CHUNK * 24 - 2:
            fwrite(self.buf, 1, self.blen, self.f)
            self.blen = 0
        # 复制数字1
        i = 24 - n
        while i < 24:
            self.buf[self.blen] = tmp[i]; self.blen += 1; i += 1
        self.buf[self.blen] = <char>32; self.blen += 1
        # 数字2（大者）写入 tmp2
        if u < v:
            x = v
        else:
            x = u
        while True:
            tmp2[i2] = <char>(48 + (x % 10)); i2 -= 1; x //= 10
            if x == 0:
                break
        i2 += 1
        # 数字2复制前再检查（防写穿 buf）
        if self.blen + (24 - i2) + 1 >= CHUNK * 24 - 2:
            fwrite(self.buf, 1, self.blen, self.f)
            self.blen = 0
        while i2 < 24:
            self.buf[self.blen] = tmp2[i2]; self.blen += 1; i2 += 1
        self.buf[self.blen] = <char>10; self.blen += 1
        self.count += 1

    cdef void flush(self):
        if self.blen > 0:
            fwrite(self.buf, 1, self.blen, self.f)
            self.blen = 0

    cdef void close(self):
        self.flush()
        fclose(self.f)

def test_random_seq(unsigned long seed, unsigned long n):
    """调试：输出前n个 random() 值（验证 MT 复刻与 CPython 一致）"""
    cdef MT19937 rng = MT19937(seed)
    cdef list out = []
    cdef unsigned long i
    for i in range(n):
        out.append(rng._random())
    return out

# ── 各图族流式生成（边生边写） ─────────────────────────────
def gnp_to_file(str path, unsigned long N, double p, unsigned long seed):
    """ER gnp 几何跳跃复刻 nx.fast_gnp_random_graph"""
    cdef MT19937 rng = MT19937(seed)
    cdef double lp = 0.0
    cdef double lr
    cdef unsigned long v = 1
    cdef long w = -1
    cdef EdgeWriter wr = EdgeWriter(path)
    import math
    if p <= 0.0:
        lp = -1e18
    elif p >= 1.0:
        lp = 1e18
    else:
        lp = math.log(1.0 - p)
    try:
        while v < N:
            if p <= 0.0:
                break
            if p >= 1.0:
                while v < N:
                    for w2 in range(v):
                        wr.emit(w2, v)
                    v += 1
                break
            lr = math.log(1.0 - rng._random())
            w = w + 1 + <long>(lr / lp)
            while w >= v and v < N:
                w = w - <long>v
                v = v + 1
            if v < N and w >= 0:
                wr.emit(<unsigned long>w, v)
    finally:
        wr.close()
    return wr.count

def gnm_to_file(str path, unsigned long N, unsigned long M, unsigned long seed):
    """ER gnm choice 序列复刻 nx.gnm_random_graph（set 判重）"""
    cdef MT19937 rng = MT19937(seed)
    cdef EdgeWriter wr = EdgeWriter(path)
    cdef unsigned long cnt = 0, u, v, a, b
    cdef unsigned long long key64
    seen = set()
    try:
        while cnt < M:
            u = rng._randbelow(N)
            v = rng._randbelow(N)
            if u == v:
                continue
            if u < v:
                a = u; b = v
            else:
                a = v; b = u
            # Windows unsigned long=32位，必须用64位key拼合 (a<<32)|b
            key64 = (<unsigned long long>a << 32) | b
            if key64 in seen:
                continue
            seen.add(key64)
            wr.emit(a, b)
            cnt += 1
    finally:
        wr.close()
    return wr.count

def ba_to_file(str path, unsigned long N, unsigned long m, unsigned long seed):
    """BA 复刻 nx.barabasi_albert_graph：repeated uint32 数组 + set targets"""
    cdef MT19937 rng = MT19937(seed)
    cdef EdgeWriter wr = EdgeWriter(path)
    cdef unsigned long i, source, cap, t, idx
    cdef unsigned long *rep = NULL
    cdef unsigned long rep_len = 0
    try:
        # 初始 star：中心0，节点1..m；repeated=[0]*m + [1..m]
        cap = m * 4 + 64
        rep = <unsigned long *>malloc(cap * sizeof(unsigned long))
        if rep == NULL:
            raise MemoryError("malloc failed")
        for i in range(m):
            rep[rep_len] = 0; rep_len += 1
        for i in range(1, m + 1):
            rep[rep_len] = i; rep_len += 1
        for i in range(1, m + 1):
            wr.emit(0, i)
        source = m + 1
        while source < N:
            targets = set()
            while len(targets) < m:
                idx = rng._randbelow(rep_len)
                targets.add(rep[idx])
            for t in targets:
                wr.emit(source, <unsigned long>t)
            # repeated.extend(targets); repeated.extend([source]*m)
            if rep_len + m + m > cap:
                cap = (rep_len + m + m) * 2 + 64
                rep = <unsigned long *>realloc(rep, cap * sizeof(unsigned long))
                if rep == NULL:
                    raise MemoryError("realloc failed")
            for t in targets:
                rep[rep_len] = <unsigned long>t; rep_len += 1
            for i in range(m):
                rep[rep_len] = source; rep_len += 1
            source += 1
    finally:
        if rep != NULL:
            free(rep)
        wr.close()
    return wr.count

def cycle_to_file(str path, unsigned long N):
    cdef EdgeWriter wr = EdgeWriter(path)
    cdef unsigned long i
    try:
        for i in range(N - 1):
            wr.emit(i, i + 1)
        if N > 2:
            wr.emit(0, N - 1)
    finally:
        wr.close()
    return wr.count

def path_to_file(str path, unsigned long N):
    cdef EdgeWriter wr = EdgeWriter(path)
    cdef unsigned long i
    try:
        for i in range(N - 1):
            wr.emit(i, i + 1)
    finally:
        wr.close()
    return wr.count

def star_to_file(str path, unsigned long N):
    cdef EdgeWriter wr = EdgeWriter(path)
    cdef unsigned long i
    try:
        for i in range(1, N):
            wr.emit(0, i)
    finally:
        wr.close()
    return wr.count

def wheel_to_file(str path, unsigned long N):
    cdef unsigned long n = N - 1
    cdef EdgeWriter wr = EdgeWriter(path)
    cdef unsigned long i
    try:
        if n < 3:
            return 0
        for i in range(1, n):
            wr.emit(0, i)
        for i in range(1, n - 1):
            wr.emit(i, i + 1)
        wr.emit(1, n - 1)
    finally:
        wr.close()
    return wr.count

def lollipop_to_file(str path, unsigned long N, unsigned long ksize):
    cdef EdgeWriter wr = EdgeWriter(path)
    cdef unsigned long i, j, s, prev, cur
    try:
        for i in range(ksize):
            for j in range(i + 1, ksize):
                wr.emit(i, j)
        if N > ksize:
            wr.emit(ksize - 1, ksize)
            prev = ksize
            for s in range(N - ksize - 1):
                cur = ksize + 1 + s
                wr.emit(prev, cur)
                prev = cur
    finally:
        wr.close()
    return wr.count

def barbell_to_file(str path, unsigned long N, unsigned long ksize):
    """复刻 nx.barbell_graph(m1=m, m2=N-2m)：左bell 0..m-1 + path m..m+m2-1 + 右bell m+m2..2m+m2-1"""
    cdef unsigned long m1 = ksize
    cdef unsigned long m2 = N - 2 * m1
    cdef EdgeWriter wr = EdgeWriter(path)
    cdef unsigned long i, j
    try:
        # 左bell 0..m1-1 完全图
        for i in range(m1):
            for j in range(i + 1, m1):
                wr.emit(i, j)
        # 连接左bell→path：(m1-1, m1)（无条件）
        wr.emit(m1 - 1, m1)
        # path 边 pairwise(m1..m1+m2-1)
        if m2 > 1:
            for i in range(m1, m1 + m2 - 1):
                wr.emit(i, i + 1)
        # 右bell m1+m2..2m1+m2-1 完全图
        for i in range(m1 + m2, 2 * m1 + m2):
            for j in range(i + 1, 2 * m1 + m2):
                wr.emit(i, j)
        # 连接 path→右bell：(m1+m2-1, m1+m2)（m2>0 时）
        if m2 > 0:
            wr.emit(m1 + m2 - 1, m1 + m2)
    finally:
        wr.close()
    return wr.count

# ── 结构图族（2026-08-17 任务指派·结构图族Cython化）──
# 语义对齐 families.py factory（nx 同参），0-based 整数节点，u<v 逐边一致。
# 注：Torus/Hypercube 的元组节点经 finalize_adj 重标号 = 本函数直接输出的整数节点。

def ladder_to_file(str path, unsigned long N):
    """复刻 nx.ladder_graph(n)（n=N//2）：上排 0..n-1 链 + 竖档 + 下排 n..2n-1 链"""
    cdef unsigned long n = N // 2
    cdef unsigned long i
    cdef EdgeWriter wr = EdgeWriter(path)
    try:
        if n == 0:
            return 0
        # 上排链 (0,1)..(n-2,n-1)
        for i in range(n - 1):
            wr.emit(i, i + 1)
        # 竖档 (i, i+n)
        for i in range(n):
            wr.emit(i, i + n)
        # 下排链 (n,n+1)..(2n-2,2n-1)
        for i in range(n - 1):
            wr.emit(i + n, i + n + 1)
    finally:
        wr.close()
    return wr.count

def prism_to_file(str path, unsigned long N):
    """复刻 nx.circular_ladder_graph(n)（n=N//2）：上环 + 竖档 + 下环"""
    cdef unsigned long n = N // 2
    cdef unsigned long i
    cdef EdgeWriter wr = EdgeWriter(path)
    try:
        if n == 0:
            return 0
        # 上环 (i, i+1 mod n)
        for i in range(n - 1):
            wr.emit(i, i + 1)
        if n > 2:
            wr.emit(0, n - 1)
        # 竖档 (i, i+n)
        for i in range(n):
            wr.emit(i, i + n)
        # 下环 (i+n, (i+1)mod n + n)
        for i in range(n - 1):
            wr.emit(i + n, i + n + 1)
        if n > 2:
            wr.emit(n, 2 * n - 1)
    finally:
        wr.close()
    return wr.count

def mobius_to_file(str path, unsigned long N):
    """复刻 families._mobius：cycle_graph(N) + 对径边 (i, i+N//2)"""
    cdef unsigned long i
    cdef unsigned long half = N // 2
    cdef EdgeWriter wr = EdgeWriter(path)
    try:
        if N < 3:
            return 0
        # 环 (i, i+1 mod N)
        for i in range(N - 1):
            wr.emit(i, i + 1)
        wr.emit(0, N - 1)
        # 对径边 (i, i+half)（i < half 时 u<v 自然成立）
        for i in range(half):
            wr.emit(i, i + half)
    finally:
        wr.close()
    return wr.count

# ── 结构图族（2026-08-17 任务指派·Cython化）
def genpetersen_to_file(str path, unsigned long N, unsigned long k):
    """复刻 nx.generalized_petersen_graph(n, k)（n=N//2）逐边一致（nx固定ID）。
    外环 0..n-1 + spoke (i, n+i) + 内环 (n+i, n+(i+k)%n)。
    [P0修复 2026-08-17] 评审反馈：bitset出现序重标号≠nx固定ID → 改回固定ID
    （nx节点ID固定：外环0..n-1，内环n..2n-1），与 nx.edges() 逐边一致。"""
    cdef unsigned long n = N // 2
    cdef unsigned long i, ik
    cdef EdgeWriter wr = EdgeWriter(path)
    try:
        if n == 0:
            return 0
        # 外环 (0,1)..(n-2,n-1), (0,n-1)
        for i in range(n - 1):
            wr.emit(i, i + 1)
        if n > 2:
            wr.emit(0, n - 1)
        # spoke (i, n+i) + 内环 (n+i, n+(i+k)%n)（nx固定ID）
        for i in range(n):
            wr.emit(i, n + i)
            ik = (i + k) % n
            wr.emit(n + i, n + ik)
    finally:
        wr.close()
    return wr.count

def torus_to_file(str path, unsigned long rows, unsigned long cols):
    """复刻 nx.grid_2d_graph(rows, cols, periodic=True) 重标号后：
    node(r,c)=r*cols+c；水平 (r,c)-(r,c+1%cols) + 垂直 (r,c)-(r+1%rows,c)"""
    cdef unsigned long r, c
    cdef unsigned long u, v1, v2
    cdef EdgeWriter wr = EdgeWriter(path)
    try:
        if rows == 0 or cols == 0:
            return 0
        for r in range(rows):
            for c in range(cols):
                u = r * cols + c
                # 水平 (r,c)-(r,(c+1)%cols)
                v1 = r * cols + (c + 1) % cols
                if v1 != u:
                    wr.emit(u, v1)
                # 垂直 (r,c)-((r+1)%rows,c)
                v2 = ((r + 1) % rows) * cols + c
                if v2 != u:
                    wr.emit(u, v2)
    finally:
        wr.close()
    return wr.count

def hypercube_to_file(str path, unsigned long q):
    """复刻 nx.hypercube_graph(q) 重标号后：node=i（0..2^q-1），边 (i, i^(1<<b)) b 位为0"""
    cdef unsigned long N = 1 << q
    cdef unsigned long i, b
    cdef EdgeWriter wr = EdgeWriter(path)
    try:
        if q == 0:
            return 0
        for i in range(N):
            for b in range(q):
                if not (i >> b) & 1:
                    wr.emit(i, i ^ (1 << b))
    finally:
        wr.close()
    return wr.count


# ── 随机正则图（2026-08-18 扩容：随机正则族 Cython 化，放开 N·d 上限）──
# 复刻 nx.random_regular_graph(d, n, seed) 3.6.1 实际算法（Steger-Wormald 多轮）：
#   1. stubs = list(range(n)) * d（循环序：stubs[i] = i % n，非每节点连续d个）
#   2. 每轮：shuffle(stubs)（Fisher-Yates，_randbelow 复刻 CPython random）
#      → 两两配对：若 s1!=s2 且 (min,max) 不在 edges → 接受；否则 potential_edges[s]+=1
#      → _suitable(edges, potential_edges) 判死（potential 键对全部已在 edges → 本轮失败）
#      → 重建 stubs = [node for node,pot in potential_edges.items() for _ in range(pot)]（插入序）
#   3. 整轮失败（_suitable False）→ 清空 edges 从头再来（RNG 不重置，同 nx while 循环）
# 正确性契约：MT19937 复刻 CPython random → 同 seed 与 nx 逐边一致（13族契约）。
# 内存：stubs N*d*4B + 边哈希 ~2*E*8B + accepted 边数组 E*8B。

from libc.string cimport memset

cdef struct EdgeSet:  # 开放寻址哈希：key = (u<<32)|v，u<v，0 表示空槽
    unsigned long long *tab
    unsigned long long cap
    unsigned long long size

# 混合散列（splitmix64 风格）：先 xor 把 u 的高位移入低位，再乘常数，最后取模。
# 教训 2026-08-18：纯 key&mask 或 低位乘法散列 → 槽位只由 v 决定 → 同 v 冲突链 O(n²)，15万对 3.7s。
cdef unsigned long long es_hash(EdgeSet *s, unsigned long long key):
    key ^= key >> 33
    key *= 0xff51afd7ed558ccdULL
    key ^= key >> 33
    key *= 0xc4ceb9fe1a85ec53ULL
    key ^= key >> 33
    return key & (s.cap - 1)

cdef void es_init(EdgeSet *s, unsigned long long E):
    cdef unsigned long long cap = 8
    while cap < 2 * E + 1:
        cap <<= 1
    s.tab = <unsigned long long *>calloc(cap, sizeof(unsigned long long))
    if s.tab == NULL:
        raise MemoryError("es_init calloc failed")
    s.cap = cap
    s.size = 0

cdef void es_free(EdgeSet *s):
    if s.tab != NULL:
        free(s.tab)
        s.tab = NULL
    s.cap = 0
    s.size = 0

cdef bint es_contains(EdgeSet *s, unsigned long long key):
    cdef unsigned long long i = es_hash(s, key)
    while s.tab[i] != 0:
        if s.tab[i] == key:
            return True
        i = (i + 1) & (s.cap - 1)
    return False

cdef void es_add(EdgeSet *s, unsigned long long key):
    cdef unsigned long long i = es_hash(s, key)
    while s.tab[i] != 0:
        if s.tab[i] == key:
            return
        i = (i + 1) & (s.cap - 1)
    s.tab[i] = key
    s.size += 1

cdef struct PotMap:  # potential_edges 复刻：keys 插入序 + cnts 计数 + node→idx 开放寻址哈希
    unsigned long long *tab    # node → idx+1（0=空）
    unsigned long long cap
    unsigned long *keys
    unsigned long *cnts
    unsigned long long n
    unsigned long long kcap

cdef void pot_init(PotMap *p, unsigned long long cap):
    p.tab = <unsigned long long *>calloc(cap, sizeof(unsigned long long))
    if p.tab == NULL:
        raise MemoryError("pot_init calloc failed")
    p.cap = cap
    p.keys = <unsigned long *>malloc(cap * sizeof(unsigned long))
    p.cnts = <unsigned long *>malloc(cap * sizeof(unsigned long))
    if p.keys == NULL or p.cnts == NULL:
        raise MemoryError("pot_init malloc failed")
    p.n = 0
    p.kcap = cap

cdef void pot_free(PotMap *p):
    if p.tab != NULL:
        free(p.tab); p.tab = NULL
    if p.keys != NULL:
        free(p.keys); p.keys = NULL
    if p.cnts != NULL:
        free(p.cnts); p.cnts = NULL
    p.cap = 0; p.kcap = 0; p.n = 0

cdef void pot_clear(PotMap *p):
    memset(p.tab, 0, p.cap * sizeof(unsigned long long))
    p.n = 0

cdef void pot_grow(PotMap *p):
    cdef unsigned long long ncap = p.cap * 2
    cdef unsigned long long *ntab = <unsigned long long *>calloc(ncap, sizeof(unsigned long long))
    cdef unsigned long long i
    cdef unsigned long long h
    if ntab == NULL:
        raise MemoryError("pot_grow calloc failed")
    for i in range(p.n):
        h = <unsigned long long>p.keys[i] & (ncap - 1)
        while ntab[h] != 0:
            h = (h + 1) & (ncap - 1)
        ntab[h] = i + 1
    free(p.tab)
    p.tab = ntab
    p.cap = ncap

cdef void pot_inc(PotMap *p, unsigned long node):
    cdef unsigned long long i = <unsigned long long>node & (p.cap - 1)
    cdef unsigned long long idx
    while p.tab[i] != 0:
        idx = p.tab[i] - 1
        if idx < p.n and p.keys[idx] == node:
            p.cnts[idx] += 1
            return
        i = (i + 1) & (p.cap - 1)
    # 新增键（插入序 append）
    if p.n >= p.kcap:
        p.keys = <unsigned long *>realloc(p.keys, p.kcap * 2 * sizeof(unsigned long))
        p.cnts = <unsigned long *>realloc(p.cnts, p.kcap * 2 * sizeof(unsigned long))
        if p.keys == NULL or p.cnts == NULL:
            raise MemoryError("pot_inc realloc failed")
        p.kcap *= 2
    if p.n + 1 > p.cap / 2:  # 负载>0.5 扩容哈希
        pot_grow(p)
        i = <unsigned long long>node & (p.cap - 1)
        while p.tab[i] != 0:
            i = (i + 1) & (p.cap - 1)
    p.keys[p.n] = node
    p.cnts[p.n] = 1
    p.tab[i] = p.n + 1
    p.n += 1

cdef bint es_suitable(EdgeSet *es, PotMap *pot):
    """复刻 nx._suitable：potential 键对全部已在 edges → False（本轮失败）"""
    cdef unsigned long long i, j
    cdef unsigned long a, b, u, v
    if pot.n == 0:
        return True
    for i in range(pot.n):
        a = pot.keys[i]
        for j in range(pot.n):
            b = pot.keys[j]
            if a == b:
                break
            if a < b:
                u = a; v = b
            else:
                u = b; v = a
            if not es_contains(es, (<unsigned long long>u << 32) | v):
                return True
    return False


def random_regular_to_file(str path, unsigned long N, unsigned long d, unsigned long seed, bint debug=False):
    """随机 d-正则图，复刻 nx.random_regular_graph(d, N, seed) 逐边一致（Steger-Wormald）。
    返回边数 E = N*d/2。d==0 → 空图（0边）。d>=N 或 N*d 奇数 → ValueError。"""
    cdef unsigned long long nd = <unsigned long long>N * d
    cdef unsigned long long E = nd // 2
    cdef MT19937 rng = MT19937(seed)
    cdef EdgeWriter wr = EdgeWriter(path)
    cdef unsigned long *stubs = NULL
    cdef unsigned long long *accepted = NULL
    cdef EdgeSet es
    cdef PotMap pot
    cdef unsigned long long i, j
    cdef unsigned long s1, s2, tmp
    cdef unsigned long long stubs_len, ecount, attempts
    cdef unsigned long long key64
    cdef unsigned long long total_rounds = 0
    cdef unsigned long long total_shuffled = 0
    cdef unsigned long long max_round_stubs = 0
    cdef double t_shuffle = 0.0, t_pair = 0.0, t_suit = 0.0, t_rebuild = 0.0, t_reset = 0.0, t_out = 0.0
    cdef double t0x, t1x
    es.tab = NULL; es.cap = 0; es.size = 0
    pot.tab = NULL; pot.cap = 0; pot.n = 0; pot.kcap = 0; pot.keys = NULL; pot.cnts = NULL
    try:
        if d >= N:
            raise ValueError(f"d ({d}) must be < N ({N})")
        if nd % 2 != 0:
            raise ValueError(f"N*d = {nd} must be even")
        if nd == 0:
            wr.close()
            return 0
        stubs = <unsigned long *>malloc(nd * sizeof(unsigned long))
        if stubs == NULL:
            raise MemoryError("malloc stubs failed")
        accepted = <unsigned long long *>malloc(E * sizeof(unsigned long long))
        if accepted == NULL:
            raise MemoryError("malloc accepted failed")
        es_init(&es, E)
        pot_init(&pot, 64)
        attempts = 0
        while True:
            attempts += 1
            if attempts > 1000000:
                raise RuntimeError("random_regular: too many attempts")
            # 重置本轮（同 nx 每次 _try_creation 新建 edges/stubs）
            t0x = time.time()
            memset(es.tab, 0, es.cap * sizeof(unsigned long long))
            es.size = 0
            ecount = 0
            for i in range(nd):
                stubs[i] = <unsigned long>(i % N)
            t1x = time.time(); t_reset += t1x - t0x
            stubs_len = nd
            while stubs_len > 0:
                total_rounds += 1
                if stubs_len > max_round_stubs:
                    max_round_stubs = stubs_len
                total_shuffled += stubs_len
                # Fisher-Yates shuffle（复刻 random.shuffle：reversed(range(1,len))）
                t0x = time.time()
                for i in range(stubs_len - 1, 0, -1):
                    j = rng._randbelow(i + 1)
                    tmp = stubs[i]; stubs[i] = stubs[j]; stubs[j] = tmp
                t1x = time.time(); t_shuffle += t1x - t0x
                # 两两配对
                t0x = time.time()
                pot_clear(&pot)
                for i in range(0, stubs_len, 2):
                    s1 = stubs[i]; s2 = stubs[i + 1]
                    if s1 > s2:
                        tmp = s1; s1 = s2; s2 = tmp
                    if s1 != s2 and not es_contains(&es, (<unsigned long long>s1 << 32) | s2):
                        key64 = (<unsigned long long>s1 << 32) | s2
                        es_add(&es, key64)
                        accepted[ecount] = key64
                        ecount += 1
                    else:
                        pot_inc(&pot, s1)
                        pot_inc(&pot, s2)
                t1x = time.time(); t_pair += t1x - t0x
                # _suitable 判死
                t0x = time.time()
                if not es_suitable(&es, &pot):
                    break  # 整轮失败 → 外层重试（RNG 不重置）
                t1x = time.time(); t_suit += t1x - t0x
                # 重建 stubs（插入序）
                t0x = time.time()
                stubs_len = 0
                for i in range(pot.n):
                    for j in range(pot.cnts[i]):
                        stubs[stubs_len] = pot.keys[i]
                        stubs_len += 1
                t1x = time.time(); t_rebuild += t1x - t0x
            if stubs_len == 0:
                break  # 成功：所有 stub 配对完毕
        if debug:
            import sys
            print(f"[debug] attempts={attempts} rounds={total_rounds} "
                  f"shuffled_total={total_shuffled} max_round_stubs={max_round_stubs}", file=sys.stderr)
            print(f"[debug] t_reset={t_reset:.3f} t_shuffle={t_shuffle:.3f} t_pair={t_pair:.3f} "
                  f"t_suit={t_suit:.3f} t_rebuild={t_rebuild:.3f} t_out={t_out:.3f}", file=sys.stderr)
        # 输出边（u<v 已保证）
        t0x = time.time()
        for i in range(E):
            wr.emit(<unsigned long>(accepted[i] >> 32), <unsigned long>(accepted[i] & 0xFFFFFFFF))
        t1x = time.time(); t_out += t1x - t0x
    finally:
        wr.close()
        if stubs != NULL:
            free(stubs)
        if accepted != NULL:
            free(accepted)
        es_free(&es)
        pot_free(&pot)
    return E
