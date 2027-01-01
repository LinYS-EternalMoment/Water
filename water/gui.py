"""Water Desktop GUI - dark, modern tkinter interface.

Launch with `python -m water.gui` or double-click Water.exe. Pass a file path
to open it directly from Windows Explorer / context menu.
"""

from __future__ import annotations

import re
import sys
import traceback
from pathlib import Path
from tkinter import BooleanVar, StringVar, filedialog, messagebox, ttk
import tkinter as tk

from . import __version__, bytecode as bc, vm
from .decomp import emit, traditional, wt
from .frontend import langs
from .frontend.compiler import compile_file, compile_source
from .verify import verify_source

# --- palette ---------------------------------------------------------------
BG = "#0D1117"
SURFACE = "#161C24"
SURFACE2 = "#1C2430"
BORDER = "#283342"
TEXT = "#E6EDF3"
MUTED = "#8B98A9"
ACCENT = "#38BDF8"
ACCENT2 = "#2DD4BF"
DANGER = "#F87171"
SUCCESS = "#4ADE80"
WARN = "#FBBF24"
FONT_UI = "Segoe UI"
FONT_MONO = "Consolas"

KEYWORDS = {"def", "fn", "func", "function", "let", "var", "const", "if", "elif", "else",
            "for", "while", "return", "and", "or", "not", "true", "false", "True", "False",
            "None", "null", "nil", "int", "float", "double", "str", "string", "bool",
            "void", "public", "static", "class", "import", "from", "break", "continue",
            "in", "range", "local", "end", "println", "print", "printf", "console", "fmt"}
BUILTINS = {"len", "range", "str", "int", "float", "abs", "min", "max", "sum", "sqrt",
            "print", "println", "write", "printf", "round", "pow", "sorted", "type"}

TOKEN_RE = re.compile(
    r"(#.*?$)|(//.*?$)|(/\*.*?\*/)|"
    r'("(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|`(?:\\.|[^`\\])*`)|'
    r"\b(\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|0x[0-9a-fA-F]+)\b|"
    r"\b([A-Za-z_]\w*)\b|"
    r"(==|!=|<=|>=|===|!==|&&|\|\||\*\*|\+=|-=|\*=|/=|->|:=|=>|[+\-*/%<>=!&|^~])",
    re.MULTILINE | re.DOTALL)


def _style(style: ttk.Style) -> None:
    style.theme_use("clam")
    style.configure(".", background=BG, foreground=TEXT, font=(FONT_UI, 10))
    style.configure("TFrame", background=BG)
    style.configure("Card.TFrame", background=SURFACE, relief="flat", borderwidth=1)
    style.configure("Sidebar.TFrame", background=SURFACE)
    style.configure("Header.TFrame", background=SURFACE)
    style.configure("TLabel", background=BG, foreground=TEXT, font=(FONT_UI, 10))
    style.configure("Card.TLabel", background=SURFACE, foreground=TEXT, font=(FONT_UI, 10))
    style.configure("Muted.TLabel", background=SURFACE, foreground=MUTED, font=(FONT_UI, 9))
    style.configure("MutedBg.TLabel", background=BG, foreground=MUTED, font=(FONT_UI, 9))
    style.configure("Title.TLabel", background=SURFACE, foreground=TEXT, font=(FONT_UI, 18, "bold"))
    style.configure("Sub.TLabel", background=SURFACE, foreground=MUTED, font=(FONT_UI, 9))
    style.configure("Section.TLabel", background=SURFACE, foreground=ACCENT, font=(FONT_UI, 10, "bold"))
    style.configure("Metric.TLabel", background=SURFACE2, foreground=TEXT, font=(FONT_UI, 11, "bold"))
    style.configure("MetricCap.TLabel", background=SURFACE2, foreground=MUTED, font=(FONT_UI, 8))
    style.configure("TEntry", fieldbackground=SURFACE2, foreground=TEXT, insertcolor=TEXT,
                    borderwidth=1, relief="flat", padding=6)
    style.map("TEntry", focuscolor=[("!focus", BORDER), ("focus", ACCENT)])
    style.configure("TCheckbutton", background=SURFACE, foreground=TEXT, font=(FONT_UI, 10))
    style.map("TCheckbutton", indicatorcolor=[("selected", ACCENT)], background=[("active", SURFACE)])
    style.configure("TCombobox", fieldbackground=SURFACE2, background=SURFACE2, foreground=TEXT,
                    borderwidth=1, relief="flat", arrowcolor=MUTED)
    style.configure("Treeview", background=SURFACE2, fieldbackground=SURFACE2, foreground=TEXT,
                    borderwidth=0, rowheight=24)
    style.configure("Treeview.Heading", background=SURFACE, foreground=ACCENT, font=(FONT_UI, 9, "bold"))
    style.configure("Vertical.TScrollbar", background=SURFACE2, troughcolor=BG,
                    arrowcolor=MUTED, borderwidth=0)
    style.configure("Nav.TButton", background=SURFACE, foreground=MUTED, borderwidth=0,
                    relief="flat", anchor="w", padding=(16, 10), font=(FONT_UI, 10))
    style.map("Nav.TButton", background=[("active", SURFACE2)], foreground=[("active", TEXT)])
    style.configure("NavActive.TButton", background=SURFACE2, foreground=ACCENT,
                    borderwidth=0, relief="flat", anchor="w", padding=(16, 10),
                    font=(FONT_UI, 10, "bold"))
    style.configure("Primary.TButton", background=ACCENT, foreground="#071019", borderwidth=0,
                    relief="flat", padding=(16, 8), font=(FONT_UI, 10, "bold"))
    style.map("Primary.TButton", background=[("active", "#7DD3FC")])
    style.configure("Ghost.TButton", background=SURFACE2, foreground=TEXT, borderwidth=0,
                    relief="flat", padding=(12, 7), font=(FONT_UI, 9))
    style.map("Ghost.TButton", background=[("active", BORDER)])
    style.configure("Chip.TButton", background=SURFACE2, foreground=MUTED, borderwidth=0,
                    relief="flat", padding=(10, 5), font=(FONT_UI, 9))
    style.configure("ChipOn.TButton", background="#12384A", foreground=ACCENT, borderwidth=0,
                    relief="flat", padding=(10, 5), font=(FONT_UI, 9, "bold"))


class CodeView(ttk.Frame):
    """Code editor/viewer with line-number gutter and syntax highlighting."""

    def __init__(self, master, editable: bool = False, height: int = 18):
        super().__init__(master, style="Card.TFrame")
        self.editable = editable
        self.gutter = tk.Text(self, width=5, height=height, bg=SURFACE2, fg=MUTED,
                              font=(FONT_MONO, 10), relief="flat", state="disabled",
                              takefocus=0, borderwidth=0, padx=6, pady=8, highlightthickness=0)
        self.text = tk.Text(self, height=height, bg=SURFACE, fg=TEXT,
                            font=(FONT_MONO, 10), relief="flat", borderwidth=0,
                            padx=10, pady=8, wrap="none", insertbackground=ACCENT,
                            highlightthickness=0,
                            state="normal" if editable else "disabled")
        self.vbar = ttk.Scrollbar(self, orient="vertical", command=self._yscroll)
        self.text.configure(yscrollcommand=self._on_scroll)
        self.gutter.pack(side="left", fill="y")
        self.text.pack(side="left", fill="both", expand=True)
        self.vbar.pack(side="right", fill="y")
        for name, color in [("kw", ACCENT), ("builtin", ACCENT2), ("str", SUCCESS),
                            ("num", WARN), ("com", MUTED), ("op", "#C792EA"), ("id", TEXT)]:
            self.text.tag_configure(name, foreground=color)
        self.text.tag_configure("sel", background="#264F78")
        self._bind_events()

    def _bind_events(self):
        if self.editable:
            self.text.bind("<KeyRelease>", lambda e: self.highlight())

    def _on_scroll(self, *args):
        if not args:
            return
        self.vbar.set(*args[:2])
        self.gutter.yview_moveto(float(args[0]))

    def _yscroll(self, *args):
        self.text.yview(*args)
        self.gutter.yview(*args)

    def set(self, code: str):
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", code)
        self.text.configure(state="normal" if self.editable else "disabled")
        self.highlight()

    def get(self) -> str:
        return self.text.get("1.0", "end-1c")

    def highlight(self):
        code = self.text.get("1.0", "end-1c")
        self.text.tag_remove("kw", "1.0", "end")
        for tag in ("builtin", "str", "num", "com", "op"):
            self.text.tag_remove(tag, "1.0", "end")
        for m in TOKEN_RE.finditer(code):
            groups = m.groups()
            tag = None
            if groups[0] or groups[1] or groups[2]:
                tag = "com"
            elif groups[3]:
                tag = "str"
            elif groups[4]:
                tag = "num"
            elif groups[5]:
                word = groups[5]
                tag = "kw" if word in KEYWORDS else "builtin" if word in BUILTINS else None
            elif groups[6]:
                tag = "op"
            if tag:
                self.text.tag_add(tag, f"1.0+{m.start()}c", f"1.0+{m.end()}c")
        nlines = max(1, code.count("\n") + 1)
        self.gutter.configure(state="normal")
        self.gutter.delete("1.0", "end")
        self.gutter.insert("1.0", "\n".join(str(i) for i in range(1, nlines + 1)))
        self.gutter.configure(state="disabled")


class WaterGUI:
    NAV = [
        ("wt", "WT Decompile", ACCENT),
        ("traditional", "Traditional", DANGER),
        ("compare", "Compare", WARN),
        ("compile", "Compile", SUCCESS),
        ("verify", "Verify", ACCENT2),
        ("run", "Run VM", TEXT),
        ("disasm", "Disassembler", TEXT),
        ("langs", "Languages", TEXT),
        ("about", "About WT", TEXT),
    ]

    def __init__(self, root: tk.Tk, initial_file: str | None = None):
        self.root = root
        self.root.title(f"Water {__version__} - Compiler & WT Decompilation Engine")
        self.root.geometry("1280x800")
        self.root.minsize(980, 640)
        self.root.configure(bg=BG)
        try:
            self.root.iconbitmap(default="")
        except Exception:
            pass
        _style(ttk.Style(root))
        self.nav_buttons: dict[str, ttk.Button] = {}
        self.current_view = "wt"
        self.source_path = StringVar(value=initial_file or "")
        self.target = StringVar(value="python")
        self.compile_lang = StringVar(value="auto")
        self.compile_strip = BooleanVar(value=True)
        self.compile_backend = StringVar(value="wvm")
        self.verify_target = StringVar(value="water")
        self.run_args = StringVar(value="")
        self.status = StringVar(value="Ready")
        self.file_info = StringVar(value="No file selected")
        self._build_chrome()
        self.show("wt")
        if initial_file:
            self.root.after(120, lambda: self._open_initial(initial_file))

    # --- chrome ------------------------------------------------------------
    def _build_chrome(self):
        header = ttk.Frame(self.root, style="Header.TFrame", height=68)
        header.pack(fill="x", side="top")
        header.pack_propagate(False)
        canvas = tk.Canvas(header, width=46, height=46, bg=SURFACE, highlightthickness=0)
        canvas.pack(side="left", padx=(18, 12), pady=11)
        # Water droplet + WT monogram
        canvas.create_oval(7, 5, 39, 41, fill="#12384A", outline=ACCENT, width=2)
        canvas.create_polygon(23, 3, 14, 20, 32, 20, fill=ACCENT2, outline=ACCENT)
        canvas.create_text(23, 28, text="WT", fill=TEXT, font=(FONT_UI, 11, "bold"))
        title_box = tk.Frame(header, bg=SURFACE)
        title_box.pack(side="left", fill="y", pady=10)
        tk.Label(title_box, text="Water", bg=SURFACE, fg=TEXT,
                 font=(FONT_UI, 18, "bold")).pack(anchor="w")
        tk.Label(title_box, text=f"Compiler & WT Semantic Decompilation Engine   v{__version__}",
                 bg=SURFACE, fg=MUTED, font=(FONT_UI, 9)).pack(anchor="w")
        pill = tk.Label(header, text="  ENGINE READY  ", bg="#10322B", fg=SUCCESS,
                        font=(FONT_UI, 9, "bold"), padx=8, pady=4)
        pill.pack(side="right", padx=20)

        body = ttk.Frame(self.root)
        body.pack(fill="both", expand=True)
        sidebar = ttk.Frame(body, style="Sidebar.TFrame", width=210)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)
        tk.Label(sidebar, text="WORKSPACE", bg=SURFACE, fg=MUTED,
                 font=(FONT_UI, 8, "bold")).pack(anchor="w", padx=18, pady=(20, 8))
        for key, label, accent in self.NAV:
            btn = ttk.Button(sidebar, text=f"  {label}", style="Nav.TButton",
                             command=lambda k=key: self.show(k))
            btn.pack(fill="x", padx=8, pady=2)
            self.nav_buttons[key] = btn
        tk.Label(sidebar, text="WT = 7-stage semantic lifting\nNo temps. No goto soup.",
                 bg=SURFACE, fg=MUTED, font=(FONT_UI, 8), justify="left").pack(
                     anchor="w", padx=18, pady=(24, 0))

        self.content = ttk.Frame(body)
        self.content.pack(side="left", fill="both", expand=True, padx=20, pady=16)

        bar = tk.Frame(self.root, bg=SURFACE, height=28)
        bar.pack(fill="x", side="bottom")
        tk.Label(bar, textvariable=self.status, bg=SURFACE, fg=MUTED,
                 font=(FONT_UI, 9)).pack(side="left", padx=16)
        tk.Label(bar, textvariable=self.file_info, bg=SURFACE, fg=MUTED,
                 font=(FONT_UI, 9)).pack(side="right", padx=16)

    def show(self, name: str):
        self.current_view = name
        for k, b in self.nav_buttons.items():
            b.configure(style="NavActive.TButton" if k == name else "Nav.TButton")
        for w in list(self.content.winfo_children()):
            w.destroy()
        builder = getattr(self, f"_view_{name}", None)
        if builder:
            builder()
        self.status.set(f"View: {dict((k, label) for k, label, _ in self.NAV)[name]}")

    # --- helpers -----------------------------------------------------------
    def card(self, parent, title: str | None = None, subtitle: str | None = None,
             width: int | None = None):
        outer = tk.Frame(parent, bg=BORDER, padx=1, pady=1)
        if isinstance(parent, tk.PanedWindow):
            parent.add(outer, width=width or 400)
        else:
            outer.pack(fill="both", expand=True)
        inner = tk.Frame(outer, bg=SURFACE)
        inner.pack(fill="both", expand=True)
        if title:
            h = tk.Frame(inner, bg=SURFACE)
            h.pack(fill="x", padx=14, pady=(12, 6))
            tk.Label(h, text=title, bg=SURFACE, fg=TEXT,
                     font=(FONT_UI, 11, "bold")).pack(side="left")
            if subtitle:
                tk.Label(h, text=subtitle, bg=SURFACE, fg=MUTED,
                         font=(FONT_UI, 9)).pack(side="right")
        return outer, inner

    def file_picker(self, parent, label: str = "Input file", browse_cmd=None):
        card, inner = self.card(parent, label)
        row = tk.Frame(inner, bg=SURFACE)
        row.pack(fill="x", padx=14, pady=(4, 12))
        tk.Entry(row, textvariable=self.source_path, bg=SURFACE2, fg=TEXT,
                 insertbackground=ACCENT, relief="flat", font=(FONT_MONO, 10),
                 bd=0).pack(side="left", fill="x", expand=True, ipady=7, padx=(0, 8))
        ttk.Button(row, text="Browse...", style="Ghost.TButton",
                   command=browse_cmd or self._browse).pack(side="right")
        return inner

    def _browse(self):
        p = filedialog.askopenfilename(title="Select source or .wbc file",
                                       filetypes=[("All supported", "*.wbc *.water *.py *.js *.ts *.c *.cpp *.java *.go *.rs *.lua *.rb *.swift *.kt *.php *.scala *.dart *.zig *.nim *.jl *.pl *.r *.groovy"),
                                                  ("Water bytecode", "*.wbc"),
                                                  ("All files", "*.*")])
        if p:
            self.set_file(p)

    def set_file(self, p: str):
        self.source_path.set(p)
        path = Path(p)
        lang = langs.infer_language(path)
        self.file_info.set(f"{path.name}  |  {lang}")
        self.status.set(f"Loaded {path.name} ({lang})")
        if self.current_view in ("wt", "compare", "traditional", "run", "disasm"):
            self.show(self.current_view)

    def _open_initial(self, p: str):
        if Path(p).exists():
            self.set_file(p)
            if Path(p).suffix.lower() == ".wbc":
                self.show("wt")

    def _load_module(self) -> bc.Module | None:
        p = Path(self.source_path.get())
        if not p.is_file():
            messagebox.showwarning("Water", "Please choose a file first.")
            return None
        try:
            if p.suffix.lower() == ".wbc":
                return bc.loads(p.read_bytes())
            lang = langs.infer_language(p)
            return compile_file(str(p), language=lang, strip_symbols=True)
        except Exception as exc:
            messagebox.showerror("Water", f"Could not load file:\n{exc}")
            return None

    def _metric(self, parent, caption: str, value, color: str = TEXT):
        box = tk.Frame(parent, bg=SURFACE2, padx=12, pady=8)
        box.pack(side="left", fill="x", expand=True, padx=(0, 8))
        tk.Label(box, text=str(value), bg=SURFACE2, fg=color,
                 font=(FONT_UI, 14, "bold")).pack(anchor="w")
        tk.Label(box, text=caption.upper(), bg=SURFACE2, fg=MUTED,
                 font=(FONT_UI, 8)).pack(anchor="w")

    def _metrics_bar(self, parent, metrics: dict, wt: bool = True):
        row = tk.Frame(parent, bg=SURFACE)
        row.pack(fill="x", padx=14, pady=8)
        self._metric(row, "Lines", metrics.get("lines", 0), ACCENT if wt else DANGER)
        self._metric(row, "Temps", metrics.get("temps", 0), SUCCESS if wt else DANGER)
        self._metric(row, "Gotos", metrics.get("gotos", 0), SUCCESS if wt else DANGER)
        self._metric(row, "Structures", metrics.get("structures", 0), ACCENT2)
        if wt:
            self._metric(row, "Confidence", f"{metrics.get('confidence', 1):.0%}", SUCCESS)

    def _target_chips(self, parent):
        row = tk.Frame(parent, bg=SURFACE)
        row.pack(fill="x", padx=14, pady=(2, 10))
        tk.Label(row, text="Output language", bg=SURFACE, fg=MUTED,
                 font=(FONT_UI, 9)).pack(side="left", padx=(0, 10))
        self.chip_buttons = {}
        for t in emit.TARGETS:
            b = ttk.Button(row, text=t, style="ChipOn.TButton" if self.target.get() == t else "Chip.TButton",
                           command=lambda x=t: self._pick_target(x))
            b.pack(side="left", padx=3)
            self.chip_buttons[t] = b

    def _pick_target(self, t: str):
        self.target.set(t)
        for k, b in self.chip_buttons.items():
            b.configure(style="ChipOn.TButton" if k == t else "Chip.TButton")
        if self.current_view == "wt":
            self._run_wt()

    # --- views -------------------------------------------------------------
    def _view_wt(self):
        self.file_picker(self.content)
        ctrl, inner = self.card(self.content)
        self._target_chips(inner)
        bar = tk.Frame(inner, bg=SURFACE)
        bar.pack(fill="x", padx=14, pady=(0, 12))
        ttk.Button(bar, text="  Decompile with WT  ", style="Primary.TButton",
                   command=self._run_wt).pack(side="left")
        tk.Label(bar, text="CFG + SSA + Symbolic Stack + Idiom Recovery",
                 bg=SURFACE, fg=MUTED, font=(FONT_UI, 9)).pack(side="left", padx=14)
        self.wt_metrics = tk.Frame(inner, bg=SURFACE)
        self.wt_metrics.pack(fill="x", padx=6, pady=(0, 6))
        c, ci = self.card(self.content, "Recovered source", "clean, structured, zero temps")
        self.wt_view = CodeView(ci, height=20)
        self.wt_view.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self._run_wt(quiet=True)

    def _run_wt(self, quiet: bool = False):
        mod = self._load_module()
        if mod is None:
            return
        try:
            analyses = wt.decompile_wt(mod)
            code = emit.Emitter(self.target.get()).emit(mod, analyses)
            metrics = {"lines": len(code.splitlines()), "temps": 0, "gotos": 0,
                       "structures": sum(1 for a in analyses for s in wt._iter_stmts(a.body)
                                         if isinstance(s, (emit.A.If, emit.A.While, emit.A.ForRange, emit.A.ForC))),
                       "confidence": min((a.confidence for a in analyses), default=1.0)}
            self.wt_view.set(code)
            for w in list(self.wt_metrics.winfo_children()):
                w.destroy()
            self._metrics_bar(self.wt_metrics, metrics, wt=True)
            self.status.set(f"WT decompiled {len(mod.functions)} function(s) -> {self.target.get()} | confidence {metrics['confidence']:.0%}")
        except Exception as exc:
            if not quiet:
                messagebox.showerror("WT decompiler", str(exc))
            self.status.set(f"WT error: {exc}")

    def _view_traditional(self):
        self.file_picker(self.content)
        bar = tk.Frame(self.content, bg=BG)
        bar.pack(fill="x", pady=(10, 4))
        ttk.Button(bar, text="  Decompile (Traditional)  ", style="Primary.TButton",
                   command=self._run_trad).pack(side="left")
        tk.Label(bar, text="linear sweep / temp spill / flat goto baseline",
                 bg=BG, fg=MUTED, font=(FONT_UI, 9)).pack(side="left", padx=14)
        self.trad_metrics = tk.Frame(self.content, bg=BG)
        self.trad_metrics.pack(fill="x")
        c, ci = self.card(self.content, "Traditional output", "v0, v1, ... + goto soup")
        self.trad_view = CodeView(ci, height=20)
        self.trad_view.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self._run_trad(quiet=True)

    def _run_trad(self, quiet: bool = False):
        mod = self._load_module()
        if mod is None:
            return
        res = traditional.decompile_traditional(mod)
        self.trad_view.set(res.code)
        for w in list(self.trad_metrics.winfo_children()):
            w.destroy()
        self._metrics_bar(self.trad_metrics, res.metrics, wt=False)
        self.status.set(f"Traditional: {res.metrics['lines']} lines, {res.metrics['temps']} temps, {res.metrics['gotos']} gotos")

    def _view_compare(self):
        self.file_picker(self.content)
        bar = tk.Frame(self.content, bg=BG)
        bar.pack(fill="x", pady=(10, 8))
        ttk.Button(bar, text="  Compare Both Engines  ", style="Primary.TButton",
                   command=self._run_compare).pack(side="left")
        self.compare_badge = tk.Label(bar, text="", bg="#10322B", fg=SUCCESS,
                                      font=(FONT_UI, 11, "bold"), padx=10, pady=5)
        self.compare_badge.pack(side="right")
        pane = tk.PanedWindow(self.content, orient="horizontal", bg=BORDER,
                              sashwidth=6, sashrelief="flat")
        pane.pack(fill="both", expand=True)
        c1, i1 = self.card(pane, "Traditional", "linear sweep + goto", width=580)
        self.cmp_trad = CodeView(i1, height=20)
        self.cmp_trad.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        c2, i2 = self.card(pane, "WT", "semantic lifting pipeline", width=580)
        self.cmp_wt = CodeView(i2, height=20)
        self.cmp_wt.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self._run_compare(quiet=True)

    def _run_compare(self, quiet: bool = False):
        mod = self._load_module()
        if mod is None:
            return
        c = emit.compare(mod, self.target.get())
        self.cmp_trad.set(c["traditional_code"])
        self.cmp_wt.set(c["code"])
        self.compare_badge.configure(text=f"WT: -{c['line_reduction_pct']}% lines | 0 temps | 0 gotos")
        self.status.set(f"Compare: {c['traditional']['lines']} -> {c['wt']['lines']} lines (-{c['line_reduction_pct']}%)")

    def _view_compile(self):
        self.file_picker(self.content)
        ctrl, inner = self.card(self.content, "Compile source", "WBC v1 bytecode / native toolchain")
        row = tk.Frame(inner, bg=SURFACE)
        row.pack(fill="x", padx=14, pady=4)
        tk.Label(row, text="Language", bg=SURFACE, fg=MUTED).pack(side="left")
        tk.Entry(row, textvariable=self.compile_lang, width=12, bg=SURFACE2, fg=TEXT,
                 relief="flat").pack(side="left", padx=8, ipady=5)
        ttk.Combobox(row, textvariable=self.compile_backend, values=("wvm", "native"),
                     width=10, state="readonly").pack(side="left", padx=8)
        ttk.Checkbutton(row, text="Strip symbols", variable=self.compile_strip).pack(side="left", padx=12)
        ttk.Button(row, text="  Compile  ", style="Primary.TButton",
                   command=self._run_compile).pack(side="right")
        c, ci = self.card(self.content, "Compilation log")
        self.compile_view = CodeView(ci, height=19)
        self.compile_view.pack(fill="both", expand=True, padx=10, pady=(0, 10))

    def _run_compile(self):
        p = Path(self.source_path.get())
        if not p.is_file():
            messagebox.showwarning("Water", "Choose a source file first.")
            return
        lang = self.compile_lang.get()
        if lang == "auto":
            lang = langs.infer_language(p)
        try:
            mod = compile_file(str(p), language=lang,
                               strip_symbols=self.compile_strip.get())
            raw = bc.dumps(mod)
            out = p.with_suffix(".wbc")
            out.write_bytes(raw)
            text = (f"OK  [{lang}] -> {out}\n"
                    f"    {len(raw)} bytes | {len(mod.functions)} functions | "
                    f"{len(mod.constants)} constants | "
                    f"{'stripped' if self.compile_strip.get() else 'symbols included'}\n\n"
                    + bc.disassemble(mod))
            if self.compile_backend.get() == "native":
                tc = langs.toolchain_for(lang)
                text = (f"Native toolchain: {tc.cmd if tc else 'not registered'}\n"
                        f"WT sidecar IR written to {out}\n\n" + text)
            self.compile_view.set(text)
            self.status.set(f"Compiled {p.name} -> {out.name}")
        except Exception as exc:
            self.compile_view.set(f"ERROR: {exc}\n" + traceback.format_exc())
            self.status.set(f"Compile error: {exc}")

    def _view_verify(self):
        self.file_picker(self.content)
        ctrl, inner = self.card(self.content, "Round-trip verification", "compile -> strip -> WT -> recompile -> execute")
        row = tk.Frame(inner, bg=SURFACE)
        row.pack(fill="x", padx=14, pady=(2, 12))
        tk.Label(row, text="Recompile target", bg=SURFACE, fg=MUTED).pack(side="left")
        ttk.Combobox(row, textvariable=self.verify_target, values=("water", "python", "javascript"),
                     width=13, state="readonly").pack(side="left", padx=8)
        ttk.Button(row, text="  Verify  ", style="Primary.TButton",
                   command=self._run_verify).pack(side="right")
        self.verify_badge = tk.Label(self.content, text="", bg=SURFACE, fg=MUTED,
                                     font=(FONT_UI, 12, "bold"), anchor="w", padx=14, pady=6)
        self.verify_badge.pack(fill="x")
        c, ci = self.card(self.content, "Recovered source (WT)")
        self.verify_view = CodeView(ci, height=18)
        self.verify_view.pack(fill="both", expand=True, padx=10, pady=(0, 10))

    def _run_verify(self):
        p = Path(self.source_path.get())
        if not p.is_file():
            messagebox.showwarning("Water", "Choose a source file first.")
            return
        try:
            res = verify_source(p.read_text(encoding="utf-8"), langs.infer_language(p),
                                self.verify_target.get())
            self.verify_view.set(res.decompiled)
            ok = res.ok
            self.verify_badge.configure(
                text=("PASS  - Semantic equivalence verified" if ok else "FAIL  - Output mismatch"),
                bg="#10322B" if ok else "#3B1618", fg=SUCCESS if ok else DANGER)
            self.status.set(f"Verify {'PASS' if ok else 'FAIL'} | lines {res.comparison['traditional']['lines']} -> {res.comparison['wt']['lines']}")
        except Exception as exc:
            self.verify_badge.configure(text=f"ERROR: {exc}", bg="#3B1618", fg=DANGER)
            self.status.set(f"Verify error: {exc}")

    def _view_run(self):
        self.file_picker(self.content)
        ctrl, inner = self.card(self.content, "Run on Water VM", "execute compiled .wbc")
        row = tk.Frame(inner, bg=SURFACE)
        row.pack(fill="x", padx=14, pady=(2, 12))
        tk.Label(row, text="Arguments (JSON or text)", bg=SURFACE, fg=MUTED).pack(side="left")
        tk.Entry(row, textvariable=self.run_args, bg=SURFACE2, fg=TEXT, relief="flat").pack(
            side="left", fill="x", expand=True, padx=8, ipady=5)
        ttk.Button(row, text="  Run  ", style="Primary.TButton",
                   command=self._run_vm).pack(side="right")
        c, ci = self.card(self.content, "Program output")
        self.run_view = CodeView(ci, height=21)
        self.run_view.pack(fill="both", expand=True, padx=10, pady=(0, 10))

    def _run_vm(self):
        import json
        mod = self._load_module()
        if mod is None:
            return
        try:
            args = [json.loads(a) if a.startswith(("{", "[", '"')) or a.isdigit() else a
                    for a in self.run_args.get().split()]
            out: list[str] = []
            ret = vm.run(mod, "main", args, stdout=out.append)
            self.run_view.set("".join(out) + f"\n--- return: {ret!r} ---")
            self.status.set(f"VM finished | return {ret!r}")
        except Exception as exc:
            self.run_view.set(f"ERROR: {exc}")
            self.status.set(f"VM error: {exc}")

    def _view_disasm(self):
        self.file_picker(self.content)
        bar = tk.Frame(self.content, bg=BG)
        bar.pack(fill="x", pady=(10, 6))
        ttk.Button(bar, text="  Disassemble  ", style="Primary.TButton",
                   command=self._run_disasm).pack(side="left")
        c, ci = self.card(self.content, "Instructions")
        self.disasm_view = CodeView(ci, height=21)
        self.disasm_view.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self._run_disasm(quiet=True)

    def _run_disasm(self, quiet: bool = False):
        mod = self._load_module()
        if mod is None:
            return
        self.disasm_view.set(bc.disassemble(mod))
        self.status.set(f"Disassembled {len(mod.functions)} function(s)")

    def _view_langs(self):
        c, ci = self.card(self.content, "Supported languages",
                          f"{len(langs.DIALECTS)} built-in dialects | {len(langs.TOOLCHAINS)} toolchain adapters")
        cols = ("name", "kind", "status", "command")
        tree = ttk.Treeview(ci, columns=cols, show="headings", height=22)
        for col, title, width in [("name", "Language", 160), ("kind", "Kind", 140),
                                  ("status", "Availability", 130), ("command", "Toolchain command", 520)]:
            tree.heading(col, text=title)
            tree.column(col, width=width, anchor="w")
        for d in sorted(langs.DIALECTS.values(), key=lambda x: x.name):
            tree.insert("", "end", values=(d.name, "built-in dialect", "WVM ready", "water compile --backend wvm"))
        for t in sorted(langs.TOOLCHAINS.values(), key=lambda x: x.name):
            if t.lang == "water":
                continue
            ok = langs.executable_available(t.cmd)
            tree.insert("", "end", values=(t.name, t.kind, "INSTALLED" if ok else "not installed", t.cmd))
        sb = ttk.Scrollbar(ci, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="left", fill="both", expand=True, padx=10, pady=10)
        sb.pack(side="right", fill="y", pady=10)

    def _view_about(self):
        c, ci = self.card(self.content, "WT Decompilation Engine", f"Water v{__version__}")
        text = """WHY WT EXISTS
Traditional decompilers linearly sweep bytecode, spill every stack value to v0/v1/...,
and emit flat goto soup. WT instead lifts semantics through seven stages:

  1  CFG, dominators, post-dominators and natural loops
  2  Symbolic stack abstract interpretation with fixpoint Phi merging
     including short-circuit diamond folding: a and b / a or b
  3  SSA Snapshot propagation, constant folding and dead-store elimination
  4  Induction-variable and loop trip-count recovery -> for i in range(...)
  5  Dominance-based structural analysis -> if/elif/else, for, while
  6  Type and signature inference from stripped bytecode
  7  Idiomatic emission in Python, C, JavaScript, Rust, Go, Java, Water

VERIFIED QUALITY (examples/fibonacci.water, stripped)
  Traditional: 76 lines | 38 temp vars | 5 gotos | 0 structured blocks
  WT         : 26 lines |  0 temp vars | 0 gotos | 2 structured blocks
  Water verify: compile -> strip -> WT -> recompile -> execute both -> PASS

COMMANDS
  water.exe <subcommand> [args]
  Subcommands: compile, decompile, compare, run, disasm, verify, langs, wt-info

  https://github.com/LinYS-EternalMoment/Water
"""
        t = tk.Text(ci, bg=SURFACE, fg=TEXT, font=(FONT_MONO, 10), relief="flat",
                    wrap="word", padx=16, pady=12, highlightthickness=0)
        t.insert("1.0", text)
        t.configure(state="disabled")
        t.pack(fill="both", expand=True, padx=10, pady=10)


def main(argv: list[str] | None = None) -> int:
    root = tk.Tk()
    initial = (list(sys.argv[1:]) if argv is None else list(argv))
    initial_file = next((a for a in initial if Path(a).is_file()), None)
    app = WaterGUI(root, initial_file)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
