# -*- coding: utf-8 -*-
"""
哈密顿路径·验证器（图形界面版）
YUNSHAO Hamilton Path Verifier · GUI
双击运行，选文件，出报告。无需命令行、无需读代码。
"""
import sys
import os
import json
import subprocess
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext

# ── 核心验证逻辑（与命令行版一致）──
# C++ 快速内核：verify_fast_v2.exe（同目录优先，失败自动回退纯 Python）
# 兼容 PyInstaller 打包：frozen 模式下二进制解压到 sys._MEIPASS
if getattr(sys, 'frozen', False):
    _BASE_DIR = sys._MEIPASS
else:
    _BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_CPP_KERNEL = os.path.join(_BASE_DIR, 'verify_fast_v2.exe')

def validate_with_cpp(graph_file, path_file, no_detail=True):
    """调用 C++ 快速内核验证。成功返回 (r, detail_path)，失败返回 None。
    no_detail=True 时不写大明细文件（1亿图从16分钟→52秒）。"""
    if not os.path.exists(_CPP_KERNEL):
        return None
    try:
        kwargs = {}
        if os.name == 'nt':
            kwargs['creationflags'] = subprocess.CREATE_NO_WINDOW
        args = [_CPP_KERNEL, graph_file, path_file]
        if no_detail:
            args.append('--no-detail')
        r = subprocess.run(args,
                           capture_output=True, timeout=3600, **kwargs)
        out = r.stdout.decode('utf-8', errors='replace').strip()
        if r.returncode != 0:
            # 内核报错（如格式错误）→ 返回 error 字符串给上层显示
            try:
                j = json.loads(out)
                if 'error' in j:
                    raise ValueError(j['error'])
            except ValueError:
                raise
            except Exception:
                return None
            raise ValueError('验证内核返回错误 (rc=%d): %s' % (r.returncode, out[:200]))
        j = json.loads(out)
        detail = j.pop('detail_path', None)
        return j, detail
    except ValueError:
        raise
    except Exception:
        return None


def strip_head_row(lines):
    """P1-D1：检测并剥离疑似 'N E' 头行。"""
    data_idx = [i for i, l in enumerate(lines) if l.strip() and not l.strip().startswith('#')]
    if len(data_idx) < 2:
        return lines, False
    first = lines[data_idx[0]].split()
    if len(first) != 2:
        return lines, False
    try:
        hN, hE = int(first[0]), int(first[1])
    except ValueError:
        return lines, False
    rest_max = -1
    for i in data_idx[1:]:
        p = lines[i].split()
        if len(p) >= 2:
            try:
                rest_max = max(rest_max, int(p[0]), int(p[1]))
            except ValueError:
                pass
    if rest_max < 0 or hN <= rest_max or hE <= rest_max:
        return lines, False
    sys.stderr.write(
        "WARNING: 图文件疑似带'N E'头行(%d %d)，已自动剥离。"
        "格式契约为纯edgelist（无头行），节点数请用 '# V=' 注释传递。\n" % (hN, hE))
    return lines[:data_idx[0]] + lines[data_idx[0] + 1:], True


def load_graph(filepath):
    """加载图文件（纯edgelist）。P1-D1 头行剥离 / P2-A2 无V提示 / P2-D1 V上限 / P2-E1 BOM容错。"""
    adj = {}
    declared_V = 0
    has_v_decl = False
    edges = set()
    with open(filepath, 'r', encoding='utf-8-sig') as f:
        raw_lines = f.readlines()
    lines, _ = strip_head_row(raw_lines)
    for lineno, line in enumerate(lines, 1):
        line = line.strip()
        if not line:
            continue
        if line.startswith('#'):
            body = line[1:].strip()
            if body.upper().startswith('V='):
                has_v_decl = True
                try:
                    declared_V = int(body[2:].split()[0])
                except (ValueError, IndexError):
                    pass
            continue
        parts = line.split()
        if len(parts) < 2:
            raise ValueError('图文件第%d行格式错误: 期望 "u v"，实际 "%s"' % (lineno, line))
        try:
            u, v = int(parts[0]), int(parts[1])
        except ValueError:
            raise ValueError('图文件第%d行: 节点号须为整数，读到 "%s"（P2-D2：非数字输入已拦截）' % (lineno, line))
        if u < 0 or v < 0:
            raise ValueError('图文件第%d行: 节点号不能为负 (%d %d)' % (lineno, u, v))
        if u == v:
            continue
        key = (min(u, v), max(u, v))
        if key not in edges:
            edges.add(key)
            adj.setdefault(u, set()).add(v)
            adj.setdefault(v, set()).add(u)
    if declared_V > 100_000_000:
        raise ValueError(
            '图文件声明 V=%d 超过上限 100000000（防异常大声明/内存DoS）。'
            '请检查 # V= 注释，或改用边推断。' % declared_V)
    if not has_v_decl:
        sys.stderr.write(
            'NOTE: 图文件未发现 "# V=" 声明，V 由边推断（孤立点可能被遗漏）: %s\n' % filepath)
    max_node = max(adj.keys()) if adj else -1
    V = max(max_node + 1, declared_V)
    return adj, V, len(edges)


def load_path(filepath):
    """P2-D2：非数字 token 明确报错（fail-closed，不静默）。"""
    path = []
    with open(filepath, 'r', encoding='utf-8-sig') as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            for tok in line.split():
                try:
                    path.append(int(tok))
                except ValueError:
                    raise ValueError('路径文件第%d行: 期望整数节点，读到非数字 "%s"' % (lineno, tok))
    return path


def verify_walk(adj, V, path):
    L = len(path)

    # P2-A1：空路径直接 FAIL（空路径在任何图上无验证意义）
    if L == 0:
        return {
            'L': 0, 'V': V, 'unique': 0,
            'real': 0, 'missing': 0, 'total_edges': 0,
            'real_rate': 0.0, 'cover_rate': 0.0, 'expansion': 0.0,
            'missing_samples': [], 'out_of_range': [],
            'full_cover': False,
            'empty_path': True,
            'repeat_count': 0, 'repeat_visits': 0,
            'annotated_chunks': ['（空路径）'], 'annotated_truncated': False,
            'annotated_full': [], 'node_visit_pos': {},
        }

    unique = len(set(path))
    total_edges = L - 1
    real = 0
    missing = 0
    missing_samples = []
    for i in range(total_edges):
        u, v = path[i], path[i + 1]
        if v in adj.get(u, set()):
            real += 1
        else:
            missing += 1
            if len(missing_samples) < 20:
                missing_samples.append((i, u, v))
    out_of_range = [n for n in path if n < 0 or n >= V]

    # 路径明细：逐节点标注首次/重复
    seen = set()
    annotated = []          # 每个元素 "节点[首]" 或 "节点[重]"
    repeat_count = 0        # 被重复访问的节点种类数
    repeat_visits = 0       # 重复访问总次数
    node_visit_pos = {}     # 节点 -> 出现位置列表
    for i, n in enumerate(path):
        node_visit_pos.setdefault(n, []).append(i)
        if n in seen:
            annotated.append('%d[重]' % n)
            repeat_visits += 1
        else:
            seen.add(n)
            annotated.append('%d[首]' % n)
    repeat_count = sum(1 for n, pos in node_visit_pos.items() if len(pos) > 1)

    # GUI报告里只展示前 DISPLAY 个标注，避免卡死
    DISPLAY = 300
    shown = annotated[:DISPLAY]
    chunks = []
    per_line = 12
    for i in range(0, len(shown), per_line):
        chunks.append(' '.join(shown[i:i + per_line]))
    annotated_truncated = len(annotated) > DISPLAY

    return {
        'L': L, 'V': V, 'unique': unique,
        'real': real, 'missing': missing, 'total_edges': total_edges,
        'real_rate': real / total_edges if total_edges else 0.0,
        'cover_rate': unique / V if V else 0.0,
        'expansion': L / V if V else 0.0,
        'missing_samples': missing_samples,
        'out_of_range': out_of_range[:10],
        'full_cover': unique == V,
        'empty_path': False,
        'repeat_count': repeat_count,
        'repeat_visits': repeat_visits,
        'annotated_chunks': chunks,
        'annotated_truncated': annotated_truncated,
        'annotated_full': annotated,
        'node_visit_pos': node_visit_pos,
    }


def export_detail(path_file, r):
    """导出路径明细文件：逐节点标注首/重 + 重复节点清单"""
    out_path = os.path.splitext(path_file)[0] + '_路径明细.txt'
    with open(out_path, 'w', encoding='utf-8') as f:
        f.write('# 哈密顿路径·路径明细\n')
        f.write('# [首]=首次到达（真正覆盖）  [重]=重复经过（绕路）\n')
        f.write('# 节点数V=%s  路径长L=%s  首次访问=%s  重复节点种类=%s  重复总次数=%s\n' % (
            format(r['V'], ','), format(r['L'], ','), format(r['unique'], ','),
            format(r['repeat_count'], ','), format(r['repeat_visits'], ',')))
        f.write('\n## 一、路径逐步标注\n')
        ann = r['annotated_full']
        for i in range(0, len(ann), 12):
            f.write(' '.join(ann[i:i + 12]) + '\n')
        f.write('\n## 二、重复访问节点清单（节点号: 出现次数 @ 位置）\n')
        repeats = [(n, pos) for n, pos in r['node_visit_pos'].items() if len(pos) > 1]
        repeats.sort(key=lambda x: -len(x[1]))
        for n, pos in repeats:
            pos_str = ','.join(str(p) for p in pos[:30])
            if len(pos) > 30:
                pos_str += ',...共%d处' % len(pos)
            f.write('  节点 %d: %d次 @ 位置[%s]\n' % (n, len(pos), pos_str))
        f.write('\n## 三、首次访问节点清单（真正覆盖的节点，按路径顺序）\n')
        seen = set()
        first_visits = []
        for n in r['annotated_full']:
            node = int(n.split('[')[0])
            if node not in seen:
                seen.add(node)
                first_visits.append(node)
        for i in range(0, len(first_visits), 15):
            f.write(' '.join(str(x) for x in first_visits[i:i + 15]) + '\n')
    return out_path


def compute_strict(r):
    """严格哈密顿路径三条件判定（基于验证结果字段，C++/Python 通用）。
    返回 (passed, errors列表)。条件：L==V + 无重复 + 全真边 + 不越界。"""
    errors = []
    if r.get('empty_path'):
        errors.append('路径为空，无验证意义（FAIL）')
        return False, errors
    # 条件1: L==V
    if r['L'] != r['V']:
        errors.append('条件1失败: L=%s != V=%s' % (format(r['L'], ','), format(r['V'], ',')))
    # 条件2: 无重复 + 覆盖 + 越界
    if r['repeat_count'] > 0:
        errors.append('条件2失败: 重复节点种类 %d 个，重复访问总次数 %d（如首个重复节点见上方标注）'
                      % (r['repeat_count'], r['repeat_visits']))
    if r['unique'] != r['V']:
        errors.append('覆盖不全: unique=%s != V=%s' % (format(r['unique'], ','), format(r['V'], ',')))
    if r['out_of_range']:
        errors.append('节点越界: %s ...' % r['out_of_range'])
    # 条件3: 全真边
    if r['missing'] > 0:
        errors.append('条件3失败: %d 条非真实边 (如%s)' % (r['missing'], r['missing_samples'][:3]))
    return len(errors) == 0, errors


def build_report(graph_file, path_file, r):
    lines = []
    lines.append('=' * 54)
    lines.append(' 哈密顿路径·验证报告（严格三条件 + 广义 walk 四类判定）')
    lines.append('=' * 54)
    lines.append('')
    lines.append('图文件:   %s' % os.path.basename(graph_file))
    lines.append('路径文件: %s' % os.path.basename(path_file))
    lines.append('')
    lines.append('【规模】')
    lines.append('  节点数 V = %s' % format(r['V'], ','))
    lines.append('  路径长 L = %s' % format(r['L'], ','))
    lines.append('')
    # ── 一、严格哈密顿路径 ──
    strict_ok, strict_errs = compute_strict(r)
    lines.append('【一、严格哈密顿路径（三条件）】')
    lines.append('  ① L==V        : %s  (%s / %s)' % ('✅' if r['L'] == r['V'] else '❌',
                format(r['L'], ','), format(r['V'], ',')))
    lines.append('  ② 无重复节点  : %s  (unique=%s, 重复节点种类=%s)' % (
        '✅' if r['repeat_count'] == 0 else '❌', format(r['unique'], ','), r['repeat_count']))
    lines.append('  ③ 全真边      : %s  (缺失=%s条)' % ('✅' if r['missing'] == 0 else '❌', r['missing']))
    lines.append('  节点范围      : %s' % ('✅ 无越界' if not r['out_of_range'] else '❌ 越界: %s' % r['out_of_range']))
    if strict_ok:
        lines.append('  ✅ PASS —— 严格哈密顿路径成立（L==V + 无重复 + 全真边）')
    else:
        lines.append('  ❌ FAIL —— 严格哈密顿路径不成立')
        for e in strict_errs:
            lines.append('      · %s' % e)
    lines.append('')
    # ── 二、广义 walk 遍历 ──
    lines.append('【二、广义 walk 遍历（四类判定）】')
    lines.append('  真边率   : %.4f%%  (%s/%s 条边真实存在)' % (
        r['real_rate'] * 100, format(r['real'], ','), format(r['total_edges'], ',')))
    lines.append('  节点覆盖 : %.4f%%  (%s/%s 节点访问)' % (
        r['cover_rate'] * 100, format(r['unique'], ','), format(r['V'], ',')))
    lines.append('  全覆盖   : %s' % ('YES' if r['full_cover'] else 'NO'))
    lines.append('  扩展系数 : %.4f  (路径长/节点数，=1.0 为严格HP，>1.0 为遍历walk)' % r['expansion'])
    walk_ok = (not r.get('empty_path') and r['missing'] == 0 and r['full_cover'] and not r['out_of_range'])
    if r.get('empty_path'):
        lines.append('  ❌ walk 判定: FAIL（路径为空，无验证意义）')
    elif walk_ok:
        lines.append('  ✅ walk 判定: PASS（全真边 + 全覆盖）')
    else:
        lines.append('  ❌ walk 判定: FAIL')
        if r['missing'] > 0:
            lines.append('     缺失边: %d 条' % r['missing'])
            for (i, u, v) in r['missing_samples']:
                lines.append('       位置%d→%d: 边(%d,%d)不存在' % (i, i + 1, u, v))
        if not r['full_cover']:
            lines.append('     未覆盖节点: %d 个' % (r['V'] - r['unique']))
        if r['out_of_range']:
            lines.append('     越界节点: %s ...' % r['out_of_range'])
    lines.append('')
    # ── 路径明细 ──
    lines.append('【路径明细·首次访问 vs 重复访问】')
    lines.append('  首次访问节点（真正覆盖）: %s 个' % format(r['unique'], ','))
    lines.append('  重复访问节点（绕路经过）: %s 个' % format(r['repeat_count'], ','))
    lines.append('  重复访问总次数        : %s 次' % format(r['repeat_visits'], ','))
    lines.append('')
    lines.append('  路径逐步标注（[首]=首次到达  [重]=重复经过）：')
    for chunk in r['annotated_chunks']:
        lines.append('    ' + chunk)
    if r['annotated_truncated']:
        if r.get('detail_full_path'):
            lines.append('    … 路径过长，完整逐步标注见导出文件：')
            lines.append('      %s' % r['detail_full_path'])
        else:
            lines.append('    … 路径过长，仅显示前300节点。需要完整明细？勾选"导出完整路径明细"再验证一次。')
    lines.append('')
    # ── 综合结论 ──
    if r.get('empty_path'):
        lines.append('【结论】FAIL')
        lines.append('  路径为空，无验证意义（空路径在任何图上均不通过）')
    elif strict_ok:
        lines.append('【结论】✅ 严格哈密顿路径 PASS')
        lines.append('  路径满足 L==V + 无重复 + 全真边，是严格哈密顿路径。')
    elif walk_ok:
        lines.append('【结论】⚠️ 严格HP FAIL，但广义 walk PASS（全真边 + 全覆盖，允许重复）')
        lines.append('  严格哈密顿路径（每节点恰好一次）在BA幂律图上为NP-hard；')
        lines.append('  walk 用 O(N) 时间换取全真边+全覆盖，工程可用（芯片布线/巡检/折叠）。')
    else:
        lines.append('【结论】❌ 严格HP FAIL 且 walk FAIL（详见上方定位）')
    lines.append('')
    lines.append('【说明】')
    lines.append('  · 严格：L==V + 无重复节点 + 每条边均为原图真实边。')
    lines.append('  · 广义 walk：全真边遍历，允许节点重复（扩展系数>1 不是缺陷）。')
    lines.append('  · 验证耗时由内置加速内核承担，1亿节点图约50秒。')
    lines.append('=' * 54)
    return '\n'.join(lines), (strict_ok or walk_ok)


# ── 图形界面 ──
class VerifierApp:
    def __init__(self, root):
        self.root = root
        root.title('YUNSHAO 路径验证器 · Open-Source Edition · v0.1')
        root.geometry('760x620')
        root.configure(bg='#0a0a1a')

        self.graph_file = None
        self.path_file = None

        ACCENT = '#4fc3f7'
        TEXT = '#e0e0e0'
        BG = '#0a0a1a'
        PANEL = '#14142a'
        FONT = ('Microsoft YaHei UI', 11)
        FONT_B = ('Microsoft YaHei UI', 11, 'bold')

        # 标题
        tk.Label(root, text='YUNSHAO 哈密顿路径验证器', font=('Microsoft YaHei UI', 16, 'bold'),
                 fg=ACCENT, bg=BG).pack(pady=(14, 2))
        tk.Label(root, text='严格哈密顿路径三条件 + 广义 walk 遍历四类判定', font=FONT,
                 fg='#888', bg=BG).pack(pady=(0, 10))

        # 文件选择区
        sel = tk.Frame(root, bg=PANEL, padx=14, pady=12)
        sel.pack(fill='x', padx=16, pady=4)

        # 图文件
        g = tk.Frame(sel, bg=PANEL)
        g.pack(fill='x', pady=4)
        tk.Label(g, text='图文件:', font=FONT_B, fg=TEXT, bg=PANEL, width=8, anchor='e').pack(side='left')
        self.lbl_graph = tk.Label(g, text='（未选择）', font=FONT, fg='#666', bg=PANEL, anchor='w')
        self.lbl_graph.pack(side='left', fill='x', expand=True, padx=6)
        tk.Button(g, text='选择图文件', font=FONT, command=self.pick_graph,
                  bg=ACCENT, fg='#000', relief='flat', padx=10).pack(side='right')

        # 路径文件
        p = tk.Frame(sel, bg=PANEL)
        p.pack(fill='x', pady=4)
        tk.Label(p, text='路径文件:', font=FONT_B, fg=TEXT, bg=PANEL, width=8, anchor='e').pack(side='left')
        self.lbl_path = tk.Label(p, text='（未选择）', font=FONT, fg='#666', bg=PANEL, anchor='w')
        self.lbl_path.pack(side='left', fill='x', expand=True, padx=6)
        tk.Button(p, text='选择路径文件', font=FONT, command=self.pick_path,
                  bg=ACCENT, fg='#000', relief='flat', padx=10).pack(side='right')

        # 导出完整明细勾选框（默认不勾=快速模式，1亿图约52秒）
        self.want_detail = tk.BooleanVar(value=False)
        tk.Checkbutton(root, text='导出完整路径明细（大图会慢 10-16 分钟，仅需要逐步标注时勾选）',
                       variable=self.want_detail, font=('Microsoft YaHei UI', 9),
                       fg='#aaa', bg=BG, selectcolor=BG, activebackground=BG,
                       activeforeground=TEXT).pack()

        # 验证按钮
        self.btn = tk.Button(root, text='开始验证', font=('Microsoft YaHei UI', 13, 'bold'),
                             command=self.run_verify, bg='#2e7d32', fg='#fff',
                             relief='flat', padx=20, pady=6)
        self.btn.pack(pady=12)

        # 结果区
        self.result = scrolledtext.ScrolledText(root, font=('Consolas', 10), bg='#0d0d1e',
                                                fg=TEXT, insertbackground=TEXT, wrap='word')
        self.result.pack(fill='both', expand=True, padx=16, pady=(0, 14))
        self.result.insert('end', '选择图文件和路径文件后，点击"开始验证"。\n\n'
                                  '图文件: 纯edgelist，每行 "u v"，#开头为注释\n'
                                  '路径文件: #注释 + 空格分隔节点序列')

    def pick_graph(self):
        fp = filedialog.askopenfilename(
            title='选择图文件',
            filetypes=[('Text files', '*.txt'), ('Edge list', '*.edges *.edgelist'), ('All files', '*.*')])
        if fp:
            self.graph_file = fp
            self.lbl_graph.config(text=os.path.basename(fp), fg='#4fc3f7')

    def pick_path(self):
        fp = filedialog.askopenfilename(
            title='选择路径文件',
            filetypes=[('Text files', '*.txt'), ('All files', '*.*')])
        if fp:
            self.path_file = fp
            self.lbl_path.config(text=os.path.basename(fp), fg='#4fc3f7')

    def run_verify(self):
        if not self.graph_file:
            messagebox.showwarning('提示', '请先选择图文件')
            return
        if not self.path_file:
            messagebox.showwarning('提示', '请先选择路径文件')
            return
        self.btn.config(state='disabled', text='验证中…')
        self.result.delete('1.0', 'end')
        self.result.insert('end', '正在加载图文件与路径文件，请稍候…\n')
        threading.Thread(target=self._verify_worker, daemon=True).start()

    def _verify_worker(self):
        try:
            # 优先 C++ 快速内核（秒级）；内核不可用时自动回退纯 Python（小图不卡）
            # 默认不导出大明细（1亿图 16分钟→52秒），勾选"导出完整明细"才写文件
            no_detail = not getattr(self, 'want_detail', False)
            cpp_result = validate_with_cpp(self.graph_file, self.path_file, no_detail=no_detail)
            if cpp_result is not None:
                r, detail_path = cpp_result
                if no_detail and detail_path:
                    detail_path = None  # 快速模式：文件未生成，不展示导出路径
                r['detail_full_path'] = detail_path
            else:
                adj, V, E = load_graph(self.graph_file)
                path = load_path(self.path_file)
                r = verify_walk(adj, V, path)
                detail_path = export_detail(self.path_file, r)
                r['detail_full_path'] = detail_path
            report, passed = build_report(self.graph_file, self.path_file, r)
            self.root.after(0, lambda: self._show_result(report, passed, detail_path))
        except Exception as e:
            self.root.after(0, lambda: self._show_error(str(e)))

    def _show_result(self, report, passed, detail_path):
        self.result.delete('1.0', 'end')
        self.result.insert('end', report)
        self.btn.config(state='normal', text='开始验证')
        if passed:
            if detail_path:
                messagebox.showinfo('验证结果',
                                    'PASS\n\n路径全真边（零虚构）+ 全覆盖。\n\n'
                                    '路径明细已导出到：\n%s\n\n'
                                    '（含逐步[首]/[重]标注 + 重复节点清单 + 首次访问清单）\n\n'
                                    '详细报告见下方文本区。' % detail_path)
            else:
                messagebox.showinfo('验证结果',
                                    'PASS\n\n路径全真边（零虚构）+ 全覆盖。\n\n'
                                    '详细报告见下方文本区。\n（需要完整路径明细？勾选"导出完整明细"再跑一次）')
        else:
            messagebox.showwarning('验证结果', 'FAIL\n\n路径未通过全真边/全覆盖验证。\n详细原因见下方文本区。')

    def _show_error(self, msg):
        self.result.delete('1.0', 'end')
        self.result.insert('end', 'ERROR: %s' % msg)
        self.btn.config(state='normal', text='开始验证')
        messagebox.showerror('错误', msg)


def main():
    root = tk.Tk()
    VerifierApp(root)
    root.mainloop()


if __name__ == '__main__':
    main()
