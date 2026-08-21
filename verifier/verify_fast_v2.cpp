// verify_fast_v2.cpp — ·哈密顿路径快速验证内核（C++17）
// 语义与 verify_gui.py 的 load_graph + load_path + verify_walk + export_detail 完全一致
// 用法: verify_fast_v2.exe <graph> <path> [--json <outfile>]
// 输出: JSON 到 stdout（或 --json 文件），错误 → stderr + JSON 内 error 字段 + exit 1
// 编译: g++ -std=c++17 -O2 -static -o verify_fast_v2.exe verify_fast_v2.cpp
//
// 设计：
//  1. 图文件流式扫描一遍（不缓存行、不建全图）
//  2. 路径边需求集合(edge_count)存内存；图边逐行命中置 0
//  3. 非法行收集到 err_lines（通常极少），扫描后统一重放报错（与 Python 顺序报错一致）
//  4. 头行剥离 P1-D1 / BOM / 自环跳过 / # V= / V上限 / 越界 全部与 Python 版一致
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cstdint>
#include <string>
#include <vector>
#include <unordered_map>
#include <unordered_set>
#include <algorithm>
#include <fstream>
#include <sstream>
#include <iostream>
#include <iomanip>

#ifdef _WIN32
#include <windows.h>
#endif

using i64 = long long;
using namespace std;

static string path_stem(const string& p) {
    size_t dot = p.find_last_of('.');
    size_t sep = p.find_last_of("/\\");
    if (dot != string::npos && (sep == string::npos || dot > sep)) return p.substr(0, dot);
    return p;
}

static bool parse_int(const char* s, int len, i64& out) {
    if (len == 0) return false;
    int i = 0;
    bool neg = false;
    if (s[i] == '-') { neg = true; i++; if (i == len) return false; }
    if (s[i] == '+') { i++; if (i == len) return false; }
    i64 v = 0;
    for (; i < len; i++) {
        if (s[i] < '0' || s[i] > '9') return false;
        v = v * 10 + (s[i] - '0');
    }
    out = neg ? -v : v;
    return true;
}

static inline i64 edge_key(i64 u, i64 v) {
    if (u > v) { i64 t = u; u = v; v = t; }
    return (u << 32) | (v & 0xFFFFFFFFLL);
}

static string json_escape(const string& s) {
    string o;
    for (unsigned char c : s) {
        if (c == '"') o += "\\\"";
        else if (c == '\\') o += "\\\\";
        else if (c == '\n') o += "\\n";
        else if (c == '\r') o += "\\r";
        else if (c == '\t') o += "\\t";
        else if (c < 0x20) { char b[8]; snprintf(b, sizeof(b), "\\u%04x", c); o += b; }
        else o += (char)c;
    }
    return o;
}

// ── 跨平台文件 IO：Windows 用宽字符（解决中文路径/UTF-8字面量在 GBK 代码页下乱码）──
static std::wstring utf8_to_wide(const std::string& s);
#ifdef _WIN32
static std::wstring utf8_to_wide(const std::string& s) {
    if (s.empty()) return L"";
    int n = MultiByteToWideChar(CP_UTF8, 0, s.c_str(), (int)s.size(), NULL, 0);
    std::wstring w(n, 0);
    MultiByteToWideChar(CP_UTF8, 0, s.c_str(), (int)s.size(), &w[0], n);
    return w;
}
static FILE* fopen_utf8(const std::string& path, const char* mode) {
    std::wstring wp = utf8_to_wide(path);
    std::wstring wm;
    for (const char* p = mode; *p; p++) wm += (wchar_t)(unsigned char)*p;
    return _wfopen(wp.c_str(), wm.c_str());
}
// 读一行（含 \r 处理），返回 false 到 EOF
static bool fread_line(FILE* f, std::string& out) {
    out.clear();
    int c;
    bool any = false;
    while ((c = fgetc(f)) != EOF) {
        any = true;
        if (c == '\n') break;
        out += (char)c;
    }
    if (!any && c == EOF) return false;
    if (!out.empty() && out.back() == '\r') out.pop_back();
    return true;
}
#else
// 非 Windows：普通 fopen（UTF-8 路径在 Linux 直接用）
static FILE* fopen_utf8(const std::string& path, const char* mode) {
    return fopen(path.c_str(), mode);
}
static bool fread_line(FILE* f, std::string& out) {
    out.clear();
    int c;
    bool any = false;
    while ((c = fgetc(f)) != EOF) {
        any = true;
        if (c == '\n') break;
        out += (char)c;
    }
    if (!any && c == EOF) return false;
    if (!out.empty() && out.back() == '\r') out.pop_back();
    return true;
}
#endif

struct Verr { string msg; explicit Verr(const string& m) : msg(m) {} };

// 非法行记录（供扫描后重放报错，与 Python 顺序一致）
struct BadLine {
    i64 line_no;      // 剥离后行号（1-based）
    string kind;      // fmt | nonint | neg
    string tok;
    string raw;
};

static string run_verify(const string& graph_file, const string& path_file) {
    // ───────── 1. 路径文件（与 load_path 一致）─────────
    vector<i64> path;
    {
        FILE* pf = fopen_utf8(path_file, "rb");
        if (!pf) throw Verr("无法打开路径文件: " + path_file);
        string line;
        i64 lineno = 0;
        while (fread_line(pf, line)) {
            lineno++;
            if (lineno == 1 && line.size() >= 3 &&
                (unsigned char)line[0] == 0xEF && (unsigned char)line[1] == 0xBB && (unsigned char)line[2] == 0xBF)
                line = line.substr(3);
            size_t b = 0;
            while (b < line.size() && (line[b] == ' ' || line[b] == '\t' || line[b] == '\r')) b++;
            if (b == line.size()) continue;
            if (line[b] == '#') continue;
            size_t i = b;
            while (i < line.size()) {
                while (i < line.size() && (line[i] == ' ' || line[i] == '\t' || line[i] == '\r')) i++;
                if (i >= line.size()) break;
                size_t j = i;
                while (j < line.size() && line[j] != ' ' && line[j] != '\t' && line[j] != '\r') j++;
                i64 tok;
                if (!parse_int(line.c_str() + i, (int)(j - i), tok))
                    throw Verr("路径文件第" + to_string(lineno) + "行: 期望整数节点，读到非数字 \"" +
                               line.substr(i, j - i) + "\"");
                path.push_back(tok);
                i = j;
            }
        }
        fclose(pf);
    }

    // ───────── 2. 路径侧统计 ─────────
    const i64 L = (i64)path.size();
    const bool empty_path = (L == 0);
    unordered_set<i64> uniq_nodes(path.begin(), path.end());
    const i64 unique = (i64)uniq_nodes.size();
    const i64 total_edges = L > 0 ? L - 1 : 0;
    unordered_map<i64, int32_t> edge_count;
    edge_count.reserve(total_edges > 0 ? (size_t)total_edges : 1);
    for (i64 i = 0; i < total_edges; i++) edge_count[edge_key(path[i], path[i + 1])]++;

    // ───────── 3. 图文件流式扫描 ─────────
    FILE* f = NULL;
#ifdef _WIN32
    f = fopen_utf8(graph_file, "rb");
#else
    f = fopen(graph_file.c_str(), "rb");
#endif
    if (!f) throw Verr("无法打开图文件: " + graph_file);

    char buf[1 << 20];
    string rest;
    bool has_v_decl = false;
    i64 declared_V = 0;
    i64 max_rest = -1;              // 首行之后所有数据行的最大节点
    bool first_pending = true;      // 首数据行还未出现
    string first_row;               // 首数据行原文
    bool first_parsed = false;      // 首行 ==2 个 token 且可解析为整数
    i64 first_n = 0, first_e = 0;
    vector<BadLine> err_lines;      // 非法行（首行之后的数据行）
    i64 stripped_lineno = 0;        // 剥离后行号（数据行+注释行都计数，与 Python enumerate 一致）
    i64 pre_comment_count = 0;      // 首行前的注释/空行行数（用于重放行号对齐）
    bool bom_done = false;

    auto handle_vdecl = [&](const string& line, size_t bb) {
        string body = line.substr(bb + 1);
        size_t bi = 0;
        while (bi < body.size() && (body[bi] == ' ' || body[bi] == '\t')) bi++;
        string up = body.substr(bi);
        if (up.size() >= 2 && (up[0] == 'V' || up[0] == 'v') && up[1] == '=') {
            string rest2 = up.substr(2);
            size_t r0 = 0;
            while (r0 < rest2.size() && (rest2[r0] == ' ' || rest2[r0] == '\t')) r0++;
            size_t r1 = r0;
            while (r1 < rest2.size() && rest2[r1] != ' ' && rest2[r1] != '\t' && rest2[r1] != '\r') r1++;
            i64 dv;
            if (parse_int(rest2.c_str() + r0, (int)(r1 - r0), dv)) {
                has_v_decl = true;
                declared_V = dv;
            }
        }
    };

    // 处理一条数据行（剥离后语义）：成功返回 true；非法 → 记录/返回 false
    auto scan_data_line = [&](const string& src_in, i64 line_no, vector<BadLine>& errs,
                              bool do_mark) -> bool {
        string src = src_in;
        if (!src.empty() && src.back() == '\r') src.pop_back();
        size_t b = 0;
        while (b < src.size() && (src[b] == ' ' || src[b] == '\t')) b++;
        // 提取前两个 token
        i64 u = 0, v = 0;
        string t0, t1;
        size_t i = b;
        int tok_idx = 0;
        bool ok0 = false, ok1 = false;
        while (i < src.size()) {
            while (i < src.size() && (src[i] == ' ' || src[i] == '\t')) i++;
            if (i >= src.size()) break;
            size_t j = i;
            while (j < src.size() && src[j] != ' ' && src[j] != '\t') j++;
            if (tok_idx == 0) { t0 = src.substr(i, j - i); ok0 = parse_int(t0.c_str(), (int)t0.size(), u); tok_idx++; }
            else if (tok_idx == 1) { t1 = src.substr(i, j - i); ok1 = parse_int(t1.c_str(), (int)t1.size(), v); tok_idx++; break; }
            i = j;
        }
        if (tok_idx < 2) {
            errs.push_back({ line_no, "fmt", src.substr(b), src });
            return false;
        }
        if (!ok0) { errs.push_back({ line_no, "nonint", t0, src }); return false; }
        if (!ok1) { errs.push_back({ line_no, "nonint", t1, src }); return false; }
        if (u < 0 || v < 0) { errs.push_back({ line_no, "neg", to_string(u) + " " + to_string(v), src }); return false; }
        if (u == v) return true;    // 自环跳过
        if (do_mark) {
            i64 k = edge_key(u, v);
            auto it = edge_count.find(k);
            if (it != edge_count.end() && it->second > 0) it->second = 0;
            if (u > max_rest) max_rest = u;
            if (v > max_rest) max_rest = v;
        } else {
            if (u > max_rest) max_rest = u;
            if (v > max_rest) max_rest = v;
        }
        return true;
    };

    bool eof = false;
    while (!eof) {
        size_t n = fread(buf, 1, sizeof(buf), f);
        if (n == 0) eof = true;
        rest.append(buf, n);
        size_t pos = 0;
        while (true) {
            size_t nl = rest.find('\n', pos);
            if (nl == string::npos) {
                if (pos > 0) rest.erase(0, pos);
                break;
            }
            string line = rest.substr(pos, nl - pos);
            pos = nl + 1;
            if (!bom_done) {
                if (line.size() >= 3 &&
                    (unsigned char)line[0] == 0xEF && (unsigned char)line[1] == 0xBB && (unsigned char)line[2] == 0xBF)
                    line = line.substr(3);
                bom_done = true;
            }
            size_t bb = 0;
            while (bb < line.size() && (line[bb] == ' ' || line[bb] == '\t')) bb++;
            bool is_comment = bb < line.size() && line[bb] == '#';
            bool is_empty = bb == line.size();
            if (is_empty) { if (first_pending) pre_comment_count++; continue; }
            if (is_comment) {
                handle_vdecl(line, bb);
                if (first_pending) pre_comment_count++;
                continue;
            }
            // 数据行
            if (first_pending) {
                first_row = line;
                first_pending = false;
                // 解析首行 token
                vector<string> ftoks;
                size_t ii = bb;
                while (ii < line.size()) {
                    while (ii < line.size() && (line[ii] == ' ' || line[ii] == '\t')) ii++;
                    if (ii >= line.size()) break;
                    size_t jj = ii;
                    while (jj < line.size() && line[jj] != ' ' && line[jj] != '\t') jj++;
                    ftoks.push_back(line.substr(ii, jj - ii));
                    ii = jj;
                }
                if (ftoks.size() == 2 && parse_int(ftoks[0].c_str(), (int)ftoks[0].size(), first_n) &&
                    parse_int(ftoks[1].c_str(), (int)ftoks[1].size(), first_e))
                    first_parsed = true;
                continue;
            }
            // 首行之后的数据行 → 剥离后行号计数（含前面所有行）
            stripped_lineno++;
            if (!scan_data_line(line, stripped_lineno, err_lines, true))
                ; // 错误已记录
        }
    }
    // 最后残留（无 \n 结尾）
    if (!rest.empty()) {
        string line = rest;
        rest.clear();
        if (!bom_done) {
            if (line.size() >= 3 &&
                (unsigned char)line[0] == 0xEF && (unsigned char)line[1] == 0xBB && (unsigned char)line[2] == 0xBF)
                line = line.substr(3);
            bom_done = true;
        }
        size_t bb = 0;
        while (bb < line.size() && (line[bb] == ' ' || line[bb] == '\t')) bb++;
        bool is_comment = bb < line.size() && line[bb] == '#';
        bool is_empty = bb == line.size();
        if (is_empty || is_comment) {
            if (is_comment) { handle_vdecl(line, bb); if (first_pending) pre_comment_count++; }
            if (is_empty && first_pending) pre_comment_count++;
        } else if (first_pending) {
            first_row = line;
            first_pending = false;
            vector<string> ftoks;
            size_t ii = bb;
            while (ii < line.size()) {
                while (ii < line.size() && (line[ii] == ' ' || line[ii] == '\t')) ii++;
                if (ii >= line.size()) break;
                size_t jj = ii;
                while (jj < line.size() && line[jj] != ' ' && line[jj] != '\t') jj++;
                ftoks.push_back(line.substr(ii, jj - ii));
                ii = jj;
            }
            if (ftoks.size() == 2 && parse_int(ftoks[0].c_str(), (int)ftoks[0].size(), first_n) &&
                parse_int(ftoks[1].c_str(), (int)ftoks[1].size(), first_e))
                first_parsed = true;
        } else {
            stripped_lineno++;
            scan_data_line(line, stripped_lineno, err_lines, true);
        }
    }
    fclose(f);

    // ───────── 4. 头行判定（与 strip_head_row 一致）─────────
    bool stripped = false;
    if (first_parsed && max_rest >= 0 && first_n > max_rest && first_e > max_rest)
        stripped = true;

    // ───────── 5. 重放：注释前导（行号对齐）→ 首行（若未剥离）→ 报错 ─────────
    // 行号：Python 剥离后 enumerate(lines, 1)，首行（未剥离时）排在 pre_comment 之后
    i64 li = pre_comment_count;   // 首行前面的注释/空行占位
    if (!first_row.empty() && !stripped) {
        li++;
        vector<BadLine> tmp;
        scan_data_line(first_row, li, tmp, true);   // 正式处理首行（标记命中 + max）
        for (auto& e : tmp) err_lines.insert(err_lines.begin(), e);  // 首行错误排最前
    }
    // 报错（按剥离后行号顺序）
    if (!err_lines.empty()) {
        sort(err_lines.begin(), err_lines.end(), [](const BadLine& a, const BadLine& b) { return a.line_no < b.line_no; });
        BadLine& e = err_lines[0];
        string msg;
        if (e.kind == "fmt")
            msg = "图文件第" + to_string(e.line_no) + "行格式错误: 期望 \"u v\"，实际 \"" + e.raw + "\"";
        else if (e.kind == "nonint")
            msg = "图文件第" + to_string(e.line_no) + "行: 节点号须为整数，读到 \"" + e.tok + "\"（P2-D2：非数字输入已拦截）";
        else
            msg = "图文件第" + to_string(e.line_no) + "行: 节点号不能为负 (" + e.tok + ")";
        throw Verr(msg);
    }

    // V 上限检查
    if (has_v_decl && declared_V > 100000000LL)
        throw Verr("图文件声明 V=" + to_string(declared_V) +
                   " 超过上限 100000000（防异常大声明/内存DoS）。请检查 \"# V=\" 注释，或改用边推断。");

    i64 Vnode = has_v_decl ? declared_V : 0;
    if (max_rest + 1 > Vnode) Vnode = max_rest + 1;

    if (!has_v_decl)
        fprintf(stderr, "NOTE: 图文件未发现 \"# V=\" 声明，V 由边推断（孤立点可能被遗漏）: %s\n", graph_file.c_str());

    // ───────── 6. verify_walk 统计 ─────────
    i64 missing = 0;
    for (auto& kv : edge_count) if (kv.second > 0) missing += kv.second;
    i64 real = total_edges - missing;
    if (real < 0) real = 0;

    vector<vector<i64>> missing_samples;
    for (i64 i = 0; i < total_edges && (i64)missing_samples.size() < 20; i++) {
        i64 k = edge_key(path[i], path[i + 1]);
        auto it = edge_count.find(k);
        if (it == edge_count.end() || it->second > 0)
            missing_samples.push_back({ i, path[i], path[i + 1] });
    }

    vector<i64> out_of_range;
    for (i64 n : path) {
        if (n < 0 || n >= Vnode) {
            out_of_range.push_back(n);
            if ((i64)out_of_range.size() >= 10) break;
        }
    }

    // 标注（前 300）+ 重复统计
    i64 repeat_count = 0, repeat_visits = 0;
    vector<string> annotated_chunks;
    bool annotated_truncated = false;
    unordered_map<i64, vector<int>> repeat_pos;
    {
        // Pass A：计数 + 前300标注（与 Python node_visit_pos/annotated 语义一致）
        unordered_map<i64, int32_t> cnt;
        cnt.reserve(path.size() > 0 ? (size_t)path.size() : 1);
        vector<string> first300;
        repeat_visits = 0;
        for (i64 i = 0; i < L; i++) {
            i64 n = path[i];
            int32_t c = ++cnt[n];
            if (c > 1) repeat_visits++;
            if ((i64)first300.size() < 300)
                first300.push_back(to_string(n) + (c == 1 ? "[首]" : "[重]"));
        }
        // 重复节点集合（出现≥2次）+ repeat_count
        unordered_set<i64> rep_nodes;
        for (auto& kv : cnt)
            if (kv.second >= 2) { repeat_count++; rep_nodes.insert(kv.first); }
        // Pass B：只记重复节点的全部位置（含首次，与 Python node_visit_pos 一致）
        for (i64 i = 0; i < L; i++) {
            i64 n = path[i];
            if (rep_nodes.count(n)) repeat_pos[n].push_back((int)i);
        }
        annotated_truncated = L > 300;
        for (size_t i = 0; i < first300.size(); i += 12) {
            string chunk;
            for (size_t j = i; j < first300.size() && j < i + 12; j++) {
                if (j > i) chunk += " ";
                chunk += first300[j];
            }
            annotated_chunks.push_back(chunk);
        }
    }

    // ───────── 7. 导出明细（与 export_detail 一致）─────────
    string detail_path = path_stem(path_file) + "_路径明细.txt";
    {
#ifdef _WIN32
        FILE* dout = fopen_utf8(detail_path, "wb");
        if (!dout) throw Verr("无法写入明细文件: " + detail_path);
        auto wb = [&](const string& s) { fwrite(s.data(), 1, s.size(), dout); };
#else
        FILE* dout = fopen(detail_path.c_str(), "wb");
        if (!dout) throw Verr("无法写入明细文件: " + detail_path);
        auto wb = [&](const string& s) { fwrite(s.data(), 1, s.size(), dout); };
#endif
        char lineBuf[512];
        string hdr = "# 哈密顿路径·路径明细\n# [首]=首次到达（真正覆盖）  [重]=重复经过（绕路）\n";
        wb(hdr);
        snprintf(lineBuf, sizeof(lineBuf),
                 "# 节点数V=%lld  路径长L=%lld  首次访问=%lld  重复节点种类=%lld  重复总次数=%lld\n\n",
                 (long long)Vnode, (long long)L, (long long)unique,
                 (long long)repeat_count, (long long)repeat_visits);
        wb(string(lineBuf));
        string s1 = "## 一、路径逐步标注\n";
        wb(s1);
        {
            unordered_set<i64> seen;
            seen.reserve(path.size() > 0 ? (size_t)path.size() : 1);
            string buf2;
            int per = 0;
            for (i64 i = 0; i < L; i++) {
                i64 n = path[i];
                bool is_first = !seen.count(n);
                if (is_first) seen.insert(n);
                string tag = is_first ? "[首]" : "[重]";
                if (per > 0) buf2 += " ";
                buf2 += to_string(n) + tag;
                per++;
                if (per == 12) { buf2 += "\n"; wb(buf2); buf2.clear(); per = 0; }
            }
            if (per > 0) { buf2 += "\n"; wb(buf2); }
        }
        string s2 = "\n## 二、重复访问节点清单（节点号: 出现次数 @ 位置）\n";
        wb(s2);
        {
            vector<pair<i64, vector<int>>> reps(repeat_pos.begin(), repeat_pos.end());
            // Python: repeats.sort(key=lambda x: -len(x[1])) 是稳定排序，
            // 次数相同时保持 node_visit_pos 插入顺序（=节点首次出现顺序）
            sort(reps.begin(), reps.end(), [](const auto& a, const auto& b) {
                if (a.second.size() != b.second.size())
                    return a.second.size() > b.second.size();
                // 同次数：首次出现位置升序（首次位置=位置列表第一个）
                return a.second[0] < b.second[0];
            });
            for (auto& kv : reps) {
                string s = "  节点 " + to_string(kv.first) + ": " + to_string(kv.second.size()) + "次 @ 位置[";
                for (size_t i = 0; i < kv.second.size() && i < 30; i++) {
                    if (i > 0) s += ",";
                    s += to_string(kv.second[i]);
                }
                if (kv.second.size() > 30) s += ",...共" + to_string(kv.second.size()) + "处";
                s += "]\n";
                wb(s);
            }
        }
        string s3 = "\n## 三、首次访问节点清单（真正覆盖的节点，按路径顺序）\n";
        wb(s3);
        {
            unordered_set<i64> seen;
            seen.reserve(path.size() > 0 ? (size_t)path.size() : 1);
            string buf3;
            int per = 0;
            for (i64 n : path) {
                if (seen.count(n)) continue;
                seen.insert(n);
                if (per > 0) buf3 += " ";
                buf3 += to_string(n);
                per++;
                if (per == 15) { buf3 += "\n"; wb(buf3); buf3.clear(); per = 0; }
            }
            if (per > 0) { buf3 += "\n"; wb(buf3); }
        }
#ifdef _WIN32
        fclose(dout);
#else
        fclose(dout);
#endif
    }

    // ───────── 8. JSON ─────────
    double real_rate = total_edges > 0 ? (double)real / (double)total_edges : 0.0;
    double cover_rate = Vnode > 0 ? (double)unique / (double)Vnode : 0.0;
    double expansion = Vnode > 0 ? (double)L / (double)Vnode : 0.0;
    // 空路径：annotated_chunks 与 Python 版一致为 ['（空路径）']
    if (empty_path && annotated_chunks.empty())
        annotated_chunks.push_back("（空路径）");
    bool full_cover = empty_path ? false : (unique == Vnode);

    ostringstream js;
    js << std::setprecision(17);
    js << "{";
    js << "\"V\":" << Vnode << ",";
    js << "\"L\":" << L << ",";
    js << "\"unique\":" << unique << ",";
    js << "\"real\":" << real << ",";
    js << "\"missing\":" << missing << ",";
    js << "\"total_edges\":" << total_edges << ",";
    js << "\"real_rate\":" << real_rate << ",";
    js << "\"cover_rate\":" << cover_rate << ",";
    js << "\"expansion\":" << expansion << ",";
    js << "\"full_cover\":" << (full_cover ? "true" : "false") << ",";
    js << "\"empty_path\":" << (empty_path ? "true" : "false") << ",";
    js << "\"repeat_count\":" << repeat_count << ",";
    js << "\"repeat_visits\":" << repeat_visits << ",";
    js << "\"has_v_decl\":" << (has_v_decl ? "true" : "false") << ",";
    js << "\"stripped_head\":" << (stripped ? "true" : "false") << ",";
    js << "\"missing_samples\":[";
    for (size_t i = 0; i < missing_samples.size(); i++) {
        if (i > 0) js << ",";
        js << "[" << missing_samples[i][0] << "," << missing_samples[i][1] << "," << missing_samples[i][2] << "]";
    }
    js << "],";
    js << "\"out_of_range\":[";
    for (size_t i = 0; i < out_of_range.size(); i++) {
        if (i > 0) js << ",";
        js << out_of_range[i];
    }
    js << "],";
    js << "\"annotated_chunks\":[";
    for (size_t i = 0; i < annotated_chunks.size(); i++) {
        if (i > 0) js << ",";
        js << "\"" << json_escape(annotated_chunks[i]) << "\"";
    }
    js << "],";
    js << "\"annotated_truncated\":" << (annotated_truncated ? "true" : "false") << ",";
    js << "\"detail_path\":\"" << json_escape(detail_path) << "\"";
    js << "}";
    return js.str();
}

int main(int argc, char* argv[]) {
#ifdef _WIN32
    // 宽字符参数：支持中文路径（Windows 下 argv 是本地代码页，命令行可能是 UTF-16）
    SetConsoleOutputCP(CP_UTF8);
    int wargc = 0;
    wchar_t** wargv = CommandLineToArgvW(GetCommandLineW(), &wargc);
    auto wide_to_utf8 = [](const wchar_t* ws) {
        int n = WideCharToMultiByte(CP_UTF8, 0, ws, -1, NULL, 0, NULL, NULL);
        std::string s(n > 0 ? n - 1 : 0, 0);
        if (n > 1) WideCharToMultiByte(CP_UTF8, 0, ws, -1, &s[0], n, NULL, NULL);
        return s;
    };
    if (wargc < 3) {
        fprintf(stderr, "用法: %s <graph> <path> [--json <outfile>]\n", argv[0]);
        return 2;
    }
    string graph_file = wide_to_utf8(wargv[1]);
    string path_file = wide_to_utf8(wargv[2]);
    string out_file;
    if (wargc >= 5 && wstring(wargv[3]) == L"--json") out_file = wide_to_utf8(wargv[4]);
    LocalFree(wargv);
#else
    if (argc < 3) {
        fprintf(stderr, "用法: %s <graph> <path> [--json <outfile>]\n", argv[0]);
        return 2;
    }
    string graph_file = argv[1];
    string path_file = argv[2];
    string out_file;
    if (argc >= 5 && string(argv[3]) == "--json") out_file = argv[4];
#endif

    try {
        string js = run_verify(graph_file, path_file);
        if (!out_file.empty()) {
            ofstream o(out_file, ios::binary);
            o.write(js.c_str(), (streamsize)js.size());
            o.close();
        } else {
            fwrite(js.c_str(), 1, js.size(), stdout);
            fputc('\n', stdout);
        }
        return 0;
    } catch (Verr& e) {
        ostringstream js;
        js << std::setprecision(17);
        js << "{\"error\":\"" << json_escape(e.msg) << "\"}";
        if (!out_file.empty()) {
            ofstream o(out_file, ios::binary);
            o.write(js.str().c_str(), (streamsize)js.str().size());
            o.close();
        } else {
            fwrite(js.str().c_str(), 1, js.str().size(), stdout);
            fputc('\n', stdout);
        }
        fprintf(stderr, "ERROR: %s\n", e.msg.c_str());
        return 1;
    }
}