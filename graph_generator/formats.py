# -*- coding: utf-8 -*-
"""
formats.py — 图导入转换链（端口自 graph_formats.py，统一头行修正）

支持：GraphML/GML/Pajek/MTX/edgelist/DIMACS
有向→无向，加权→忽略权重（目标求解工具为无向无权）
导入后统一走 finalize_adj 重标号 + 统一头行（P0-1/P0-3）
"""
import os
import xml.etree.ElementTree as ET

_EXT_MAP = {
    '.graphml': 'graphml',
    '.gml': 'gml',
    '.net': 'pajek',
    '.mtx': 'mtx',
    '.edgelist': 'edgelist',
    '.edges': 'edgelist',
    '.gr': 'dimacs',
    '.txt': 'auto',
}

SUPPORTED_FILTER = [
    ("所有支持的图文件", "*.graphml *.gml *.net *.mtx *.edgelist *.edges *.gr *.txt"),
    ("GraphML", "*.graphml"),
    ("GML", "*.gml"),
    ("Pajek", "*.net"),
    ("Matrix Market", "*.mtx"),
    ("边列表", "*.edgelist *.edges *.txt"),
    ("DIMACS", "*.gr"),
    ("所有文件", "*.*"),
]


def detect_format(path):
    ext = os.path.splitext(path)[1].lower()
    fmt = _EXT_MAP.get(ext, 'auto')
    if fmt == 'auto':
        try:
            with open(path, 'r', encoding='utf-8', errors='replace') as f:
                head = f.read(512).strip().lower()
            if head.startswith('<?xml') or '<graphml' in head:
                return 'graphml'
            if head.startswith('graph'):
                return 'gml'
            if head.startswith('*vertices') or head.startswith('*arcs') or head.startswith('*edges'):
                return 'pajek'
            if head.startswith('%%matrixmarket'):
                return 'mtx'
            first = head.split('\n')[0]
            if first.startswith('p ') or first.startswith('c '):
                return 'dimacs'
        except Exception:
            pass
        return 'edgelist'
    return fmt


class Graph:
    """极简无向图（整数节点，邻接集合）"""
    def __init__(self):
        self.adj = {}
        self.directed = False
        self.weighted = False

    def add_node(self, u):
        if u not in self.adj:
            self.adj[u] = set()

    def add_edge(self, u, v):
        self.add_node(u)
        self.add_node(v)
        if u != v:
            self.adj[u].add(v)
            self.adj[v].add(u)

    def nodes(self):
        return list(self.adj.keys())

    def edges(self):
        seen = set()
        for u in self.adj:
            for v in self.adj[u]:
                if (v, u) not in seen:
                    seen.add((u, v))
                    yield (u, v)

    def n(self):
        return len(self.adj)

    def e(self):
        return sum(len(s) for s in self.adj.values()) // 2

    def to_adj_list(self):
        """→ list[set]（重标号 0..n-1）"""
        mp = {v: i for i, v in enumerate(self.nodes())}
        n = len(self.adj)
        adj = [set() for _ in range(n)]
        for u, v in self.edges():
            adj[mp[u]].add(mp[v])
            adj[mp[v]].add(mp[u])
        return adj, n


def _parse_graphml(path):
    G = Graph()
    tree = ET.parse(path)
    root = tree.getroot()
    ns = ''
    if root.tag.startswith('{'):
        ns = root.tag.split('}')[0] + '}'
    for node in root.iter(ns + 'node'):
        nid = node.get('id')
        G.add_node(nid)
    for edge in root.iter(ns + 'edge'):
        s, t = edge.get('source'), edge.get('target')
        if edge.get('directed') == 'true':
            G.directed = True
        G.add_edge(s, t)
    return G


def _parse_gml(path):
    import re
    G = Graph()
    with open(path, 'r', encoding='utf-8', errors='replace') as f:
        text = f.read()
    for m in re.finditer(r'node\s*\[(.*?)\]', text, re.DOTALL):
        block = m.group(1)
        idm = re.search(r'\bid\s+(\S+)', block)
        lbl = re.search(r'\blabel\s+"?([^"\]]+)"?', block)
        if idm:
            G.add_node(idm.group(1))
        elif lbl:
            G.add_node(lbl.group(1).strip())
    for m in re.finditer(r'edge\s*\[(.*?)\]', text, re.DOTALL):
        block = m.group(1)
        sm = re.search(r'\bsource\s+(\S+)', block)
        tm = re.search(r'\btarget\s+(\S+)', block)
        if 'weight' in block:
            G.weighted = True
        if sm and tm:
            G.add_edge(sm.group(1), tm.group(1))
    return G


def _parse_pajek(path):
    G = Graph()
    section = None
    with open(path, 'r', encoding='utf-8', errors='replace') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            low = line.lower()
            if low.startswith('*vertices'):
                section = 'v'
                continue
            if low.startswith('*arcs') or low.startswith('*edges'):
                section = 'e'
                if low.startswith('*arcs'):
                    G.directed = True
                continue
            if low.startswith('*'):
                section = None
                continue
            if section == 'v':
                parts = line.split()
                if parts:
                    G.add_node(parts[0])
            elif section == 'e':
                parts = line.split()
                if len(parts) >= 2:
                    if len(parts) >= 3:
                        G.weighted = True
                    G.add_edge(parts[0], parts[1])
    return G


def _parse_mtx(path):
    G = Graph()
    header_seen = False
    with open(path, 'r', encoding='utf-8', errors='replace') as f:
        for line in f:
            line = line.strip()
            if line.startswith('%%') or line.startswith('%'):
                continue
            if not line:
                continue
            parts = line.split()
            if not header_seen:
                if len(parts) == 3 and all(p.isdigit() for p in parts):
                    header_seen = True
                    continue
                header_seen = True
            if len(parts) >= 2 and parts[0].lstrip('-').isdigit() and parts[1].lstrip('-').isdigit():
                i, j = int(parts[0]), int(parts[1])
                if len(parts) >= 3:
                    try:
                        float(parts[2])
                        G.weighted = True
                    except ValueError:
                        pass
                G.add_edge(i, j)
    return G


def _parse_edgelist(path):
    G = Graph()
    with open(path, 'r', encoding='utf-8', errors='replace') as f:
        for line in f:
            line = line.strip()
            if not line or line[0] in '#%cC':
                continue
            parts = line.split()
            if len(parts) >= 2:
                if len(parts) >= 3:
                    G.weighted = True
                G.add_edge(parts[0], parts[1])
    return G


def convert_to_adj(src_path):
    """任意支持格式 → (adj, n) 邻接表（统一重标号 0..n-1）。"""
    fmt = detect_format(src_path)
    warnings = []
    if fmt == 'graphml':
        G = _parse_graphml(src_path)
    elif fmt == 'gml':
        G = _parse_gml(src_path)
    elif fmt == 'pajek':
        G = _parse_pajek(src_path)
    elif fmt == 'mtx':
        G = _parse_mtx(src_path)
    elif fmt == 'dimacs':
        raise ValueError("DIMACS文件直接传给求解器（不转换）")
    else:
        G = _parse_edgelist(src_path)
    if G.n() == 0:
        raise ValueError(f"无法解析图文件（空图）：{src_path}")
    if G.directed:
        warnings.append("有向图已转为无向图")
    if G.weighted:
        warnings.append("加权图已忽略权重")
    return G.to_adj_list(), warnings, fmt