# -*- coding: utf-8 -*-
"""
gui.py — YUNSHAO 图生成器 v0.2（多图族升级版）

设计依据：图生成器v0.2设计 v1.2（2026-08-16）
功能：
  1. 图族下拉（38+ 图族全量）+ 动态参数区
  2. 防呆（validate_params 拦截 + 稠密图二次确认）
  3. 后台线程生成 + root.after 回主线程（Tk 线程安全，P1-1）
  4. 参数切换缓存（P1-5：切族前存 Entry 值，切回恢复）
  5. 生成结果 → 直接喂求解器或导出（edgelist / 多格式）

线程安全（写死硬约束）：
  - 后台工作线程只做纯计算与文件写，绝不触碰任何 tk widget
  - 结果经 queue.Queue 传回
  - 主线程 root.after(100) 轮询 → 在主线程赋值 self.adj 并更新控件
"""
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import os
import sys
import time
import queue
import shutil
import threading
import traceback

# ── debug 日志（R22：初始化/用户操作/外部资源加载/异常 traceback）──
_DEBUG_LOG_PATH = os.environ.get('YUNSHAO_DEBUG_LOG') or None
_debug_lock = threading.Lock()


def _debug_log_path():
    """日志落盘：env 指定 > exe 同目录（打包后） > 模块目录（源码运行）"""
    global _DEBUG_LOG_PATH
    if _DEBUG_LOG_PATH:
        return _DEBUG_LOG_PATH
    if getattr(sys, 'frozen', False):
        base = os.path.dirname(sys.executable)
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    _DEBUG_LOG_PATH = os.path.join(base, '图生成器_debug.log')
    return _DEBUG_LOG_PATH


def _debug_log(kind, msg):
    """追加写 {name}_debug.log；失败静默（日志不得影响主功能）。
    kind ∈ {init, op, load, error}"""
    try:
        with _debug_lock:
            with open(_debug_log_path(), 'a', encoding='utf-8') as f:
                f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] [{kind}] {msg}\n")
    except Exception:
        pass


from families import (FAMILY_FACTORY, PARAM_SPEC, validate_params,
                      generate, finalize_adj, _est_edges, save_edges)
import structures
import formats


def _res_dir():
    if getattr(sys, 'frozen', False):
        return getattr(sys, '_MEIPASS', os.path.dirname(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


DESKTOP = os.path.join(os.path.expanduser('~'), 'Desktop')
VERSION = "v0.2"
APP_NAME = f"YUNSHAO 图生成器 {VERSION}"

# ── 主题 ──
BG       = '#0a0a1a'
BG_PANEL = '#0d0d18'
BG_CARD  = '#0d0d20'
TEXT_TITLE = '#d8e8f8'
TEXT_BODY  = '#c0d0f0'
TEXT_DIM   = '#8899aa'
GREEN  = '#00cc88'
RED    = '#ff4455'
YELLOW = '#ffaa00'
BRAND  = '#2250b0'
ACCENT = '#00ffcc'

FONT_TITLE = ('Microsoft YaHei UI', 13, 'bold')
FONT_BODY  = ('Microsoft YaHei UI', 10)
FONT_MONO  = ('Consolas', 10)
FONT_SMALL = ('Microsoft YaHei UI', 8)


# ── 超时分档（N3 修订） ──
def timeout_for(family, params):
    """大N族自动放宽超时（Grid-1M=1200s / ER-1M=1800s / E>1e6→1800s / E>5e6→3000s）"""
    try:
        E = _est_edges(family, params)
    except Exception:
        E = 0
    if E > 5_000_000:
        return 3000
    if E > 1_000_000:
        return 1800
    if family in ('Grid-1000x1000', 'Torus-36'):
        return 1200
    if family.startswith('ER-'):
        return 1800
    return 600


def graph_stats(adj):
    V = len(adj)
    if V == 0:
        return "空图"
    E = sum(len(adj[v]) for v in range(V)) // 2
    degrees = [len(adj[v]) for v in range(V)]
    avg_deg = sum(degrees) / V
    max_deg = max(degrees)
    min_deg = min(degrees)
    deg_dist = {}
    for d in degrees:
        deg_dist[d] = deg_dist.get(d, 0) + 1
    lines = [
        f"节点数 V = {V}",
        f"边数   E = {E}",
        f"平均度 = {avg_deg:.2f}",
        f"最大度 = {max_deg}",
        f"最小度 = {min_deg}",
        "",
        "度分布 (前10):",
    ]
    for d, cnt in sorted(deg_dist.items(), key=lambda x: -x[1])[:10]:
        lines.append(f"  度={d:>4}: {cnt:>5}个节点 ({cnt / V * 100:5.1f}%)")
    return '\n'.join(lines)


class GenApp:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title(APP_NAME)
        self.root.geometry('1000x760')
        self.root.configure(bg=BG)
        self.root.minsize(860, 640)

        self.adj = None
        self.graph_V = 0
        self.graph_meta = {}
        self.export_dir = DESKTOP
        self._family_params_cache = {}   # P1-5 参数切换缓存 {family: {name: value_str}}
        self._gen_queue = queue.Queue()  # 后台线程结果队列
        self._busy = False
        self._closing = False
        self._gen_thread = None

        self._build()
        # 生命周期修复：关窗接管
        self.root.protocol('WM_DELETE_WINDOW', lambda: _close_app(self))
        self.root.after(100, self._poll_gen_queue)
        # R22 debug 日志：初始化 + 外部资源加载（gen_core.pyd）
        _debug_log('init', f'{APP_NAME} 启动  frozen={getattr(sys, "frozen", False)} exe={sys.executable}')
        try:
            import gen_core
            _debug_log('load', f'gen_core.pyd 加载成功 → Cython快速路径可用 ({gen_core.__file__})')
        except Exception as e:
            _debug_log('load', f'gen_core.pyd 加载失败（回退Python流式）: {e}')

    def _build(self):
        tk.Label(self.root, text=APP_NAME, font=FONT_TITLE,
                 fg=TEXT_TITLE, bg=BG).pack(pady=(10, 5))

        style = ttk.Style()
        style.theme_use('clam')
        style.configure('TNotebook', background=BG, borderwidth=0)
        style.configure('TNotebook.Tab', background=BG_PANEL, foreground=TEXT_BODY,
                        font=FONT_BODY, padding=[14, 5])
        style.map('TNotebook.Tab',
                  background=[('selected', BRAND)],
                  foreground=[('selected', 'white')])

        self.nb = ttk.Notebook(self.root, style='TNotebook')
        self.nb.pack(fill='both', expand=True, padx=10, pady=5)

        self._build_gen_tab()
        self._build_import_tab()
        self._build_source_tab()

    # ── Tab1: 多图族生成 ──
    def _build_gen_tab(self):
        tab = tk.Frame(self.nb, bg=BG_PANEL)
        self.nb.add(tab, text=' 图生成 ')

        # 图族下拉
        fam_row = tk.Frame(tab, bg=BG_PANEL)
        fam_row.pack(fill='x', padx=10, pady=(10, 2))
        tk.Label(fam_row, text='图族:', font=FONT_BODY, fg=TEXT_BODY, bg=BG_PANEL).pack(side='left')
        self.fam_var = tk.StringVar()
        families_list = list(FAMILY_FACTORY.keys())
        self.fam_combo = ttk.Combobox(fam_row, textvariable=self.fam_var, font=FONT_BODY,
                                      width=30, state='readonly', values=families_list)
        self.fam_combo.pack(side='left', padx=5)
        self.fam_combo.current(families_list.index('BA无标度'))
        self.fam_combo.bind('<<ComboboxSelected>>', lambda e: self._on_family_selected())

        # 结构图快捷说明
        self.fam_desc = tk.Label(tab, text='', font=FONT_SMALL, fg=TEXT_DIM, bg=BG_PANEL, anchor='w')
        self.fam_desc.pack(fill='x', padx=12)

        # 动态参数区
        self.param_frame = tk.Frame(tab, bg=BG_PANEL)
        self.param_frame.pack(fill='x', padx=10, pady=4)
        self.param_widgets = {}   # name → Entry
        self._rebuild_param_area()

        # 按钮行
        btn = tk.Frame(tab, bg=BG_PANEL)
        btn.pack(fill='x', padx=10, pady=5)
        tk.Button(btn, text='生成图', font=FONT_BODY, bg=BRAND, fg='white',
                  relief='flat', padx=18, pady=2, command=self._generate).pack(side='left', padx=2)
        tk.Button(btn, text='保存图文件', font=FONT_BODY, bg='#1a3a5c', fg='white',
                  relief='flat', padx=16, pady=2, command=self._save_graph).pack(side='left', padx=2)
        tk.Button(btn, text='写入求解器格式', font=FONT_BODY, bg='#2a2a4c', fg=TEXT_BODY,
                  relief='flat', padx=14, pady=2, command=self._save_strict).pack(side='left', padx=2)

        # 导出目录行
        dir_row = tk.Frame(tab, bg=BG_PANEL)
        dir_row.pack(fill='x', padx=10, pady=(2, 2))
        tk.Label(dir_row, text='导出目录:', font=FONT_BODY, fg=TEXT_BODY, bg=BG_PANEL).pack(side='left')
        self.export_dir_var = tk.StringVar(value=self.export_dir)
        self.en_dir = tk.Entry(dir_row, textvariable=self.export_dir_var, font=FONT_MONO,
                               bg='#111122', fg=ACCENT, relief='flat')
        self.en_dir.pack(side='left', fill='x', expand=True, padx=(4, 4), ipady=3)
        tk.Button(dir_row, text='改目录', font=FONT_SMALL, bg='#2a2a4c', fg='white',
                  relief='flat', padx=8, command=self._choose_dir).pack(side='left')

        # 状态
        self.gen_status = tk.Label(tab, text='就绪', font=FONT_SMALL, fg=TEXT_DIM, bg=BG_PANEL, anchor='w')
        self.gen_status.pack(fill='x', padx=12)

        # 输出区
        self.gen_tx = tk.Text(tab, font=FONT_MONO, bg=BG_CARD, fg=TEXT_BODY,
                              relief='flat', state='disabled', wrap='word')
        self.gen_tx.pack(fill='both', expand=True, padx=10, pady=(5, 10))

        self._show_fam_desc()

    # ── 动态参数区重建 ──
    def _rebuild_param_area(self):
        for w in self.param_frame.winfo_children():
            w.destroy()
        self.param_widgets = {}

        fam = self.fam_var.get()
        spec = PARAM_SPEC.get(fam, [])
        cached = self._family_params_cache.get(fam, {})

        row = tk.Frame(self.param_frame, bg=BG_PANEL)
        row.pack(fill='x', pady=2)

        for i, (pname, label, default, validator) in enumerate(spec):
            # 缓存优先，默认值兜底
            init_val = cached.get(pname, default)
            tk.Label(row, text=label + ':', font=FONT_BODY, fg=TEXT_BODY,
                     bg=BG_PANEL).pack(side='left', padx=(8, 2))
            en = tk.Entry(row, font=FONT_MONO, bg='#111122', fg=TEXT_BODY,
                          width=10, relief='flat')
            en.insert(0, str(init_val))
            en.pack(side='left', padx=(0, 6), ipady=3)
            self.param_widgets[pname] = en
            if i > 0 and i % 5 == 0:
                row = tk.Frame(self.param_frame, bg=BG_PANEL)
                row.pack(fill='x', pady=2)

    # ── 图族切换：缓存当前值 → 重建参数区 ──
    def _on_family_selected(self):
        # 保存上一次图族的参数（P1-5）
        old_fam = getattr(self, '_last_fam', None)
        if old_fam and self.param_widgets:
            self._family_params_cache[old_fam] = {n: w.get() for n, w in self.param_widgets.items()}
        self._last_fam = self.fam_var.get()
        self._rebuild_param_area()
        self._show_fam_desc()

    def _show_fam_desc(self):
        fam = self.fam_var.get()
        desc = ''
        if fam in ('Cycle-1M', 'Grid-1000x1000', 'Petersen', 'SmallWorld-k4',
                   'SmallWorld-k6', 'BA-m3', 'BA-m10', 'Regular-d4', 'Regular-d6',
                   'ER-p2e-5', 'ER-p1e-5', 'Hypercube-Q20', 'Torus-36'):
            desc = '36图族（默认大N=1e6，可调小）'
        elif fam.startswith('ER'):
            desc = 'ER三条件防呆：E≤5e7 / N≤1e6 / N·p≤5e5'
        elif fam == '完全图 K_n':
            desc = 'K_n：N≤1000 放行；N>1000 需二次确认（稠密图）'
        elif fam == '配置模型':
            desc = '配置模型：自环/重边自动清洗，清洗后边数暴跌将拒绝'
        elif fam == '随机正则':
            desc = '随机正则：N·d 必须为偶数，预估边数 N·d/2≤5e7（内存保护上限）'
        elif fam == 'Watts-Strogatz':
            desc = 'Watts-Strogatz：k 必须为偶数，p∈[0,1]'
        if fam in ('Ladder', 'Prism', 'Mobius', '皇冠图', '莫比乌斯梯',
                   'GenPetersen k=2', 'GenPetersen k=3'):
            desc = desc + ('  ' if desc else '') + 'N 必须为偶数'
        self.fam_desc.config(text=desc)

    def _collect_params(self):
        """从 Entry 读参数（经 validator 校验），返回 (ok, params, err)"""
        fam = self.fam_var.get()
        spec = PARAM_SPEC.get(fam, [])
        params = {}
        for pname, label, default, validator in spec:
            en = self.param_widgets.get(pname)
            if en is None:
                continue
            raw = en.get().strip()
            if not raw:
                raw = str(default)
            if validator is not None:
                ok, msg = validator(raw, params)
                if not ok:
                    return False, None, msg
            else:
                params[pname] = raw
        return True, params, ''

    # ── 生成（后台线程 + root.after）──
    def _generate(self):
        if self._busy:
            messagebox.showwarning('提示', '已有生成任务进行中，请稍候')
            return
        fam = self.fam_var.get()
        _debug_log('op', f'用户点击生成 图族={fam}')

        # 防呆前置：K1000-complete 等固定参数族跳过参数校验
        if fam == 'K1000-complete':
            ok, params, err = True, {}, ''
        elif fam == 'K500_500-bipartite':
            ok, params, err = True, {}, ''
        elif fam == 'Hypercube-Q20':
            ok, params, err = True, {'q': 20}, ''
        elif fam == 'Grid-1000x1000':
            ok, params, err = True, {}, ''
        elif fam == 'Torus-36':
            ok, params, err = True, {}, ''
        elif fam == 'BalancedTree':
            ok, params, err = self._collect_params()
        elif fam in structures_names():
            ok, params, err = self._collect_params()
            # 结构图 N 校验
            if ok:
                N = int(params.get('N', 100))
                if N < 2:
                    ok, err = False, f'节点数N至少为2（当前{N}）'
        else:
            ok, params, err = self._collect_params()

        if not ok:
            messagebox.showerror('参数错误', err)
            return

        # 防呆：validate_params（返回 need_confirm → 二次确认）
        try:
            vok, vmsg, need_confirm = validate_params(fam, params)
        except Exception as e:
            messagebox.showerror('参数错误', str(e))
            return
        if not vok:
            messagebox.showerror('参数错误', vmsg)
            return
        if need_confirm:
            r = messagebox.askyesno('稠密图确认',
                                    f'{fam} N={params.get("N")} 将生成稠密图\n'
                                    f'预估边数 E≈{_est_edges(fam, params):,}'
                                    f'\n\n识别到稠密图。是否继续？（建议改用稀疏图族）')
            if not r:
                return

        # 启动后台线程（P1-1：纯计算+写文件，不碰tk）
        self._busy = True
        self.gen_status.config(text=f'生成中…（{fam}，超时上限 {timeout_for(fam, params)}s）', fg=YELLOW)
        _debug_log('op', f'参数校验通过 启动后台线程 {fam} {params}')
        self._gen_thread = threading.Thread(target=self._gen_worker, args=(fam, params), daemon=True)
        self._gen_thread.start()

    def _gen_worker(self, fam, params):
        """后台线程：只做纯计算与文件写，结果入队。绝不触碰 tk。"""
        t0 = time.time()
        try:
            # 自动保存文件名
            d = self._cur_dir_safe()
            safe = fam.replace(' ', '_').replace('/', '_')
            key = ''
            if 'N' in params:
                key += f'_N{params["N"]}'
            if 'm' in params:
                key += f'_m{params["m"]}'
            if 'seed' in params:
                key += f'_seed{params["seed"]}'
            fname = f'{safe}{key}.txt'
            fp = os.path.join(d, fname)

            # 结构图走流式，其余走 FAMILY_FACTORY
            # [2026-08-17 GUI修复] 结构图大N（Prism 1e8）原 collect_stream+邻接表
            # 内存爆炸（14.7GB/IO 0MB）→ 优先 Cython 快路径（families.generate），
            # 无Cython快路径或语义不一致族（Wheel/GenPetersen）用 structures 流式写文件
            if fam in structures_names():
                estN = 0
                if 'N' in params:
                    estN = int(params['N'])
                elif 'rows' in params and 'cols' in params:
                    estN = int(params['rows']) * int(params['cols'])
                elif 'q' in params:
                    estN = 1 << int(params['q'])
                # families 语义与 structures 一致的8族（Cycle/Path/Ladder/Prism/Mobius/
                # Lollipop/Torus/Hypercube）→ 直接走 families.generate（Cython快路径）
                cython_compat = fam in ('Cycle', 'Path', 'Ladder', 'Prism', 'Mobius',
                                        'Lollipop', 'Torus', 'Hypercube')
                if cython_compat:
                    adj, n, m = generate(fam, params, out=fp, head=False)  # strict 引擎兼容
                    realN, E = n, m
                    if adj is not None and len(adj) < 200000:
                        pass  # 小N保持 adj（下方统计）
                    else:
                        adj = None  # 大N流式 adj=None（文件已写好）
                elif estN <= 200000:
                    edges, E, realN = structures.generate_stream(fam, params)
                    adj = [set() for _ in range(realN)]
                    for u, v in edges:
                        adj[u].add(v)
                        adj[v].add(u)
                    meta = f'{fam} {params}'
                    save_edges(adj, fp, realN, E, meta, head=False)  # strict 引擎兼容
                else:
                    realN, E = structures.generate_stream_to_file(fam, params, fp)
                    adj = None
            else:
                adj, n, m = generate(fam, params, out=fp, head=False)  # strict 引擎兼容
                realN, E = n, m

            dt = time.time() - t0
            _debug_log('op', f'生成完成 {fam} {params} → {fp} V={realN} E={E} dt={dt:.2f}s')
            # 性能改造适配：流式大图 adj=None（文件已写好）
            if adj is not None and len(adj) < 200000:
                stats = graph_stats(adj)
            else:
                stats = f"节点数 V = {realN}（大图跳过统计）"
            self._gen_queue.put({'type': 'ok', 'fam': fam, 'params': params,
                                 'adj': adj, 'V': realN, 'E': E,
                                 'fp': fp, 'fname': fname, 'dt': dt, 'stats': stats})
        except Exception as e:
            _debug_log('error', f'生成异常 {fam} {params}\n{traceback.format_exc()}')
            self._gen_queue.put({'type': 'err', 'fam': fam, 'err': str(e),
                                 'dt': time.time() - t0})

    def _cur_dir_safe(self):
        """后台线程读取导出目录（不碰tk，用 StringVar 值——只读 StringVar 是线程安全的）"""
        try:
            v = self.export_dir_var.get()
        except Exception:
            v = None
        d = (v or '').strip() or DESKTOP
        if not os.path.isdir(d):
            d = DESKTOP
        return d

    # ── 主线程轮询队列（P1-1 硬约束）──
    def _poll_gen_queue(self):
        try:
            while True:
                r = self._gen_queue.get_nowait()
                self._busy = False
                if r['type'] == 'ok':
                    self.adj = r['adj']
                    self.graph_V = r['V']
                    self.graph_meta = {'family': r['fam'], 'params': r['params'],
                                       'V': r['V'], 'E': r['E'], 'fp': r['fp']}
                    self._render_result(r)
                else:
                    self.gen_status.config(text=f"生成失败: {r['err']}", fg=RED)
                    self._append_tx(f"❌ 生成失败: {r['err']}\n")
        except queue.Empty:
            pass
        self.root.after(100, self._poll_gen_queue)

    def _render_result(self, r):
        self.gen_status.config(text=f"✅ {r['fam']} 生成完成 ({r['dt']:.3f}s)：V={r['V']}, E={r['E']}", fg=GREEN)
        self._append_tx(f"=== {r['fam']} 生成完成 ({r['dt']:.3f}s) ===\n\n")
        self._append_tx(r['stats'] + '\n\n')
        self._append_tx(f"✅ 已自动保存:\n   {r['fp']}\n")
        self._append_tx(f"   目标: 导出目录 {os.path.dirname(r['fp'])}\n")

        # 前15条边预览（小图）
        if r['V'] <= 2000 and r['E'] <= 5000:
            self._append_tx('\n前15条边:\n')
            cnt = 0
            for u in range(len(r['adj'])):
                for v in sorted(r['adj'][u]):
                    if v > u:
                        self._append_tx(f"  ({u}, {v})\n")
                        cnt += 1
                        if cnt >= 15:
                            break
                if cnt >= 15:
                    break
            if r['E'] > 15:
                self._append_tx(f"  ... 共{r['E']}条边\n")

    def _append_tx(self, text):
        self.gen_tx.config(state='normal')
        self.gen_tx.insert('end', text)
        self.gen_tx.see('end')
        self.gen_tx.config(state='disabled')

    # ── Tab2: 导入 ──
    def _build_import_tab(self):
        tab = tk.Frame(self.nb, bg=BG_PANEL)
        self.nb.add(tab, text=' 导入图 ')

        btn = tk.Frame(tab, bg=BG_PANEL)
        btn.pack(fill='x', padx=10, pady=(10, 5))
        tk.Button(btn, text='选择图文件导入', font=FONT_BODY, bg=BRAND, fg='white',
                  relief='flat', padx=16, pady=2, command=self._import_graph).pack(side='left', padx=2)

        self.imp_status = tk.Label(tab, text='支持: GraphML/GML/Pajek/MTX/edgelist/DIMACS',
                                   font=FONT_SMALL, fg=TEXT_DIM, bg=BG_PANEL, anchor='w')
        self.imp_status.pack(fill='x', padx=12, pady=4)

        self.imp_tx = tk.Text(tab, font=FONT_MONO, bg=BG_CARD, fg=TEXT_BODY,
                              relief='flat', state='disabled', wrap='word')
        self.imp_tx.pack(fill='both', expand=True, padx=10, pady=(5, 10))

    def _import_graph(self):
        fp = filedialog.askopenfilename(
            title='选择图文件',
            initialdir=self.export_dir,
            filetypes=formats.SUPPORTED_FILTER)
        if not fp:
            return
        try:
            (adj, n), warnings, fmt = formats.convert_to_adj(fp)
            self.adj = adj
            self.graph_V = n
            E = sum(len(adj[v]) for v in range(n)) // 2
            self.graph_meta = {'family': f'导入({fmt})', 'params': {'file': fp},
                               'V': n, 'E': E, 'fp': fp}
            self.imp_tx.config(state='normal')
            self.imp_tx.delete('1.0', 'end')
            self.imp_tx.insert('end', f'✅ 导入成功 ({fmt})\n')
            self.imp_tx.insert('end', f'   文件: {fp}\n')
            self.imp_tx.insert('end', f'   V={n}, E={E}\n')
            for w in warnings:
                self.imp_tx.insert('end', f'   ⚠️ {w}\n')
            self.imp_tx.insert('end', '\n' + graph_stats(adj) + '\n')
            self.imp_tx.config(state='disabled')
            self.imp_status.config(text=f'已导入: {os.path.basename(fp)} (V={n}, E={E})', fg=GREEN)
        except Exception as e:
            messagebox.showerror('导入失败', str(e))

    # ── Tab3: 源代码 ──
    def _build_source_tab(self):
        tab = tk.Frame(self.nb, bg=BG_PANEL)
        self.nb.add(tab, text=' 源代码 ')

        sel = tk.Frame(tab, bg=BG_PANEL)
        sel.pack(fill='x', padx=10, pady=(10, 5))
        tk.Label(sel, text='查看:', font=FONT_BODY, fg=TEXT_BODY, bg=BG_PANEL).pack(side='left')
        self.src_var = tk.StringVar()
        self.src_combo = ttk.Combobox(sel, textvariable=self.src_var, font=FONT_BODY,
                                      width=50, state='readonly')
        self.src_combo.pack(side='left', padx=5)
        self.src_files = [
            'families.py — 38+图族工厂与防呆',
            'structures.py — 12结构图流式',
            'formats.py — 图导入转换链',
            'gui.py — 本工具GUI',
        ]
        self.src_combo['values'] = self.src_files
        self.src_combo.current(0)
        self.src_combo.bind('<<ComboboxSelected>>', lambda e: self._show_source())

        frame = tk.Frame(tab, bg=BG_CARD)
        frame.pack(fill='both', expand=True, padx=10, pady=(5, 10))
        self.src_tx = tk.Text(frame, font=FONT_MONO, bg=BG_CARD, fg=TEXT_BODY,
                              relief='flat', wrap='none')
        ysb = ttk.Scrollbar(frame, orient='vertical', command=self.src_tx.yview)
        xsb = ttk.Scrollbar(frame, orient='horizontal', command=self.src_tx.xview)
        self.src_tx.configure(yscrollcommand=ysb.set, xscrollcommand=xsb.set)
        self.src_tx.grid(row=0, column=0, sticky='nsew')
        ysb.grid(row=0, column=1, sticky='ns')
        xsb.grid(row=1, column=0, sticky='ew')
        frame.grid_rowconfigure(0, weight=1)
        frame.grid_columnconfigure(0, weight=1)
        self._show_source()

    def _show_source(self):
        idx = self.src_combo.current()
        fname = ['families.py', 'structures.py', 'formats.py', 'gui.py'][idx]
        path = os.path.join(_res_dir(), 'src', fname)
        if not os.path.exists(path):
            path = os.path.join(os.path.dirname(os.path.abspath(__file__)), fname)
        self.src_tx.config(state='normal')
        self.src_tx.delete('1.0', 'end')
        try:
            with open(path, encoding='utf-8') as f:
                src = f.read()
            self.src_tx.insert('end', f'# ── {fname} ──\n\n')
            self.src_tx.insert('end', src)
        except OSError:
            self.src_tx.insert('end', f'(无法读取 {fname} 的源代码)\n')
        self.src_tx.config(state='disabled')

    # ── 操作 ──
    def _choose_dir(self):
        d = filedialog.askdirectory(title='选择导出目录', initialdir=self.export_dir)
        if d:
            self.export_dir = d
            self.export_dir_var.set(d)

    def _save_graph(self):
        if self.adj is None and not self.graph_meta.get('fp'):
            messagebox.showwarning('提示', '请先生成图')
            return
        cur_dir = self.export_dir_var.get().strip() or self.export_dir
        if os.path.isdir(cur_dir):
            self.export_dir = cur_dir
        fam = self.graph_meta.get('family', 'graph')
        fp = filedialog.asksaveasfilename(
            defaultextension='.txt',
            filetypes=[('Text files', '*.txt'), ('All files', '*.*')],
            initialdir=self.export_dir,
            initialfile=f"{fam}_{self.graph_V}.txt")
        if not fp:
            return
        # 大图（adj=None）→ 直接复制已生成文件（C级拷贝，不卡UI）
        if self.adj is None:
            src = self.graph_meta.get('fp')
            if src and os.path.exists(src):
                shutil.copyfile(src, fp)
                E = self.graph_meta.get('E', 0)
            else:
                messagebox.showerror('错误', '生成文件缺失，无法保存')
                return
        else:
            E = save_edges(self.adj, fp, self.graph_V,
                           sum(len(self.adj[v]) for v in range(self.graph_V)) // 2,
                           f"{fam}", head=True)
        self.export_dir = os.path.dirname(fp)
        self.export_dir_var.set(self.export_dir)
        self._append_tx(f'\n✅ 已保存图文件(head版):\n   {fp}\n   V={self.graph_V}, E={E}\n')
        messagebox.showinfo('已保存', f'图文件已保存到：\n\n{fp}')

    def _save_strict(self):
        """写 strict 引擎兼容格式（纯edgelist头部，元信息尾部）"""
        if self.adj is None:
            messagebox.showwarning('提示', '请先生成图')
            return
        cur_dir = self.export_dir_var.get().strip() or self.export_dir
        if os.path.isdir(cur_dir):
            self.export_dir = cur_dir
        fam = self.graph_meta.get('family', 'graph')
        fp = filedialog.asksaveasfilename(
            defaultextension='.txt',
            filetypes=[('Text files', '*.txt'), ('All files', '*.*')],
            initialdir=self.export_dir,
            initialfile=f"{fam}_{self.graph_V}_strict.txt")
        if not fp:
            return
        # 大图（adj=None）→ 复制已生成 strict 文件（head=False 已按 strict 写出）
        if self.adj is None:
            src = self.graph_meta.get('fp')
            if src and os.path.exists(src):
                shutil.copyfile(src, fp)
                E = self.graph_meta.get('E', 0)
            else:
                messagebox.showerror('错误', '生成文件缺失，无法保存')
                return
        else:
            E = save_edges(self.adj, fp, self.graph_V,
                           sum(len(self.adj[v]) for v in range(self.graph_V)) // 2,
                           f"{fam}", head=False)
        self.export_dir = os.path.dirname(fp)
        self.export_dir_var.set(self.export_dir)
        self._append_tx(f'\n✅ 已保存 strict 引擎格式:\n   {fp}\n   V={self.graph_V}, E={E}\n')
        messagebox.showinfo('已保存', f'strict 格式已保存到：\n\n{fp}')


def structures_names():
    return [t[0] for t in structures.STRUCT_TARGETS]


def _close_app(app):
    """关窗事件：置标志 → 等生成线程(2s) → destroy → os._exit(0) 兜底"""
    app._closing = True
    try:
        if app._gen_thread is not None and app._gen_thread.is_alive():
            app._gen_thread.join(timeout=2)
    except Exception:
        pass
    try:
        app.root.destroy()
    except Exception:
        pass
    os._exit(0)  # PyInstaller 环境必杀干净进程



def main():
    app = GenApp()
    app.root.mainloop()
    # mainloop 退出（关窗）→ os._exit 兜底
    os._exit(0)


if __name__ == '__main__':
    main()