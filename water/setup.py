"""Water Setup - Windows installer with component options.

Can be run as a GUI wizard (default), silently for QA
(`python -m water.setup --install-to <dir> --silent`), or as an uninstaller
(`Water-Uninstall.exe --uninstall`).
"""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import BooleanVar, StringVar, filedialog, messagebox, ttk

APP = "Water"
VERSION = "1.0.0"

OPTIONS = [
    ("desktop", "Create desktop shortcut", True),
    ("startmenu", "Create Start Menu folder", True),
    ("context", "Add Windows right-click menu (WT decompile / compile)", True),
    ("assoc", "Associate .wbc files with Water", True),
    ("path", "Add install folder to user PATH", True),
    ("registry", "Create registry uninstall entry", True),
    ("launch", "Launch Water after installation", True),
]

BG = "#0D1117"
SURFACE = "#161C24"
BORDER = "#283342"
TEXT = "#E6EDF3"
MUTED = "#8B98A9"
ACCENT = "#38BDF8"
ACCENT2 = "#2DD4BF"
SUCCESS = "#4ADE80"
FONT = "Segoe UI"


def resource(name: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    for candidate in (base / "gui" / name, base / "cli" / name,
                      base / name, base / "dist" / name):
        if candidate.exists():
            return candidate
    return base / name


def default_dir() -> str:
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return str(Path(local) / APP)


def _shortcut(lnk: Path, target: Path, desc: str = "") -> None:
    lnk.parent.mkdir(parents=True, exist_ok=True)
    ps = (
        "$s = New-Object -ComObject WScript.Shell; "
        f"$l = $s.CreateShortcut('{lnk}'); "
        f"$l.TargetPath = '{target}'; "
        f"$l.IconLocation = '{target},0'; "
        f"$l.Description = '{desc or APP}'; "
        "$l.Save()"
    )
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                   capture_output=True, text=True, check=False)


def _broadcast_env() -> None:
    try:
        HWND_BROADCAST, WM_SETTINGCHANGE = 0xFFFF, 0x001A
        ctypes.windll.user32.SendMessageTimeoutW(
            HWND_BROADCAST, WM_SETTINGCHANGE, 0, "Environment", 0x0002, 3000, None)
    except Exception:
        pass


def _reg():
    import winreg
    return winreg


def register_components(dest: Path, opts: dict[str, bool], log) -> None:
    if os.name != "nt":
        return
    winreg = _reg()
    HKCU = winreg.HKEY_CURRENT_USER
    gui_exe = dest / "Water.exe"
    cli_exe = dest / "water-cli.exe"

    if opts.get("desktop"):
        desktop = Path(os.path.join(os.environ.get("USERPROFILE", ""), "Desktop"))
        if not desktop.exists():
            desktop = Path(subprocess.check_output(
                ["powershell", "-NoProfile", "-Command",
                 "[Environment]::GetFolderPath('Desktop')"], text=True).strip())
        _shortcut(desktop / f"{APP}.lnk", gui_exe, "Water - Compiler & WT Decompiler")
        log("Desktop shortcut created")

    if opts.get("startmenu"):
        programs = Path(subprocess.check_output(
            ["powershell", "-NoProfile", "-Command",
             "[Environment]::GetFolderPath('Programs')"], text=True).strip())
        folder = programs / APP
        folder.mkdir(parents=True, exist_ok=True)
        _shortcut(folder / f"{APP}.lnk", gui_exe, "Water Desktop GUI")
        _shortcut(folder / "Water CLI.lnk", cli_exe, "Water command line")
        log("Start Menu folder created")

    if opts.get("context"):
        k1 = r"Software\Classes\*\shell\Water.WT\command"
        k2 = r"Software\Classes\*\shell\Water.Compile\command"
        with winreg.CreateKey(HKCU, k1) as k:
            winreg.SetValueEx(k, None, 0, winreg.REG_SZ,
                              f'"{cli_exe}" decompile "%1" --mode wt --target python')
        with winreg.CreateKey(HKCU, r"Software\Classes\*\shell\Water.WT") as k:
            winreg.SetValueEx(k, "Icon", 0, winreg.REG_SZ, f'"{gui_exe}",0')
        with winreg.CreateKey(HKCU, k2) as k:
            winreg.SetValueEx(k, None, 0, winreg.REG_SZ,
                              f'"{cli_exe}" compile "%1" --strip')
        with winreg.CreateKey(HKCU, r"Software\Classes\*\shell\Water.Compile") as k:
            winreg.SetValueEx(k, "Icon", 0, winreg.REG_SZ, f'"{gui_exe}",0')
        log("Right-click menu registered")

    if opts.get("assoc"):
        with winreg.CreateKey(HKCU, r"Software\Classes\.wbc") as k:
            winreg.SetValueEx(k, None, 0, winreg.REG_SZ, "Water.WBC.1")
        with winreg.CreateKey(HKCU, r"Software\Classes\Water.WBC.1") as k:
            winreg.SetValueEx(k, None, 0, winreg.REG_SZ, "Water Bytecode")
        with winreg.CreateKey(HKCU, r"Software\Classes\Water.WBC.1\DefaultIcon") as k:
            winreg.SetValueEx(k, None, 0, winreg.REG_SZ, f'"{gui_exe}",0')
        with winreg.CreateKey(HKCU, r"Software\Classes\Water.WBC.1\shell\open\command") as k:
            winreg.SetValueEx(k, None, 0, winreg.REG_SZ, f'"{gui_exe}" "%1"')
        log(".wbc file association registered")

    if opts.get("path"):
        with winreg.OpenKey(HKCU, "Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE) as k:
            try:
                val, typ = winreg.QueryValueEx(k, "Path")
            except FileNotFoundError:
                val, typ = "", winreg.REG_EXPAND_SZ
            parts = [p.strip() for p in val.split(";") if p.strip()]
            if str(dest).lower() not in {p.lower() for p in parts}:
                parts.append(str(dest))
                winreg.SetValueEx(k, "Path", 0, typ or winreg.REG_EXPAND_SZ, ";".join(parts))
        _broadcast_env()
        log("User PATH updated")

    if opts.get("registry"):
        key = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP}"
        with winreg.CreateKey(HKCU, key) as k:
            winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, f"{APP} {VERSION}")
            winreg.SetValueEx(k, "DisplayVersion", 0, winreg.REG_SZ, VERSION)
            winreg.SetValueEx(k, "Publisher", 0, winreg.REG_SZ, "BestMoment")
            winreg.SetValueEx(k, "InstallLocation", 0, winreg.REG_SZ, str(dest))
            winreg.SetValueEx(k, "UninstallString", 0, winreg.REG_SZ,
                              f'"{dest / "Water-Uninstall.exe"}" --uninstall')
            winreg.SetValueEx(k, "NoModify", 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(k, "NoRepair", 0, winreg.REG_DWORD, 1)
            exe = dest / "Water.exe"
            winreg.SetValueEx(k, "EstimatedSize", 0, winreg.REG_DWORD,
                              int(exe.stat().st_size // 1024) if exe.exists() else 16000)
        log("Registry uninstall entry created")


def install(dest: Path, opts: dict[str, bool], log) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    log(f"Installing to {dest}")
    files = [("Water.exe", resource("Water.exe")),
             ("water-cli.exe", resource("water-cli.exe")),
             ("README.md", resource("README.md")),
             ("LICENSE", resource("LICENSE"))]
    for name, src in files:
        if src.is_file():
            shutil.copy2(src, dest / name)
            log(f"  copied {name}")
        else:
            log(f"  warning: {name} not found")
    ex_src = resource("examples")
    if ex_src.is_dir():
        shutil.copytree(ex_src, dest / "examples", dirs_exist_ok=True)
        log("  copied examples/")
    # Installer itself doubles as the uninstaller
    self_exe = Path(sys.executable)
    if getattr(sys, "frozen", False) and self_exe.is_file():
        shutil.copy2(self_exe, dest / "Water-Uninstall.exe")
        log("  copied Water-Uninstall.exe")
    (dest / "water.bat").write_bytes(b'@echo off\r\n"%~dp0water-cli.exe" %*\r\n')
    log("  created water.bat command shim")
    register_components(dest, opts, log)
    if opts.get("launch"):
        gui = dest / "Water.exe"
        if gui.is_file():
            subprocess.Popen([str(gui)])
            log("Water launched")


def uninstall(dest: Path, log) -> None:
    dest = dest.resolve()
    is_install = ((dest / "Water.exe").is_file() and
                  (dest / "Water-Uninstall.exe").is_file())
    if dest.name.lower() != "water" and not is_install:
        log(f"Refusing to remove unexpected directory: {dest}")
        return
    if os.name == "nt":
        winreg = _reg()
        HKCU = winreg.HKEY_CURRENT_USER
        desktop = Path(os.path.join(os.environ.get("USERPROFILE", ""), "Desktop"))
        for p in (desktop / f"{APP}.lnk",):
            if p.exists():
                p.unlink()
        programs = Path(subprocess.check_output(
            ["powershell", "-NoProfile", "-Command",
             "[Environment]::GetFolderPath('Programs')"], text=True).strip())
        sm = programs / APP
        if sm.is_dir():
            shutil.rmtree(sm, ignore_errors=True)
        for key in (r"Software\Classes\*\shell\Water.WT",
                    r"Software\Classes\*\shell\Water.Compile",
                    r"Software\Classes\.wbc",
                    r"Software\Classes\Water.WBC.1",
                    rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP}"):
            try:
                winreg.DeleteKey(HKCU, key)
            except OSError:
                pass
        # remove subkeys of Water.WBC.1 before parent (recursive cleanup helper)
        def delete_tree(root_key: str):
            try:
                with winreg.OpenKey(HKCU, root_key) as k:
                    i = 0
                    while True:
                        try:
                            sub = winreg.EnumKey(k, i)
                        except OSError:
                            break
                        delete_tree(root_key + "\\" + sub)
                        i += 1
                winreg.DeleteKey(HKCU, root_key)
            except OSError:
                pass
        for key in (r"Software\Classes\*\shell\Water.WT\command",
                    r"Software\Classes\*\shell\Water.Compile\command",
                    r"Software\Classes\Water.WBC.1\DefaultIcon",
                    r"Software\Classes\Water.WBC.1\shell\open\command"):
            try:
                winreg.DeleteKey(HKCU, key)
            except OSError:
                pass
        delete_tree(r"Software\Classes\Water.WBC.1")
        delete_tree(r"Software\Classes\*\shell\Water.WT")
        delete_tree(r"Software\Classes\*\shell\Water.Compile")
        try:
            with winreg.OpenKey(HKCU, "Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE) as k:
                val, typ = winreg.QueryValueEx(k, "Path")
                parts = [p.strip() for p in val.split(";") if p.strip() and p.strip().lower() != str(dest).lower()]
                winreg.SetValueEx(k, "Path", 0, typ or winreg.REG_EXPAND_SZ, ";".join(parts))
            _broadcast_env()
        except OSError:
            pass
        log("Shortcuts and registry entries removed")
    if dest.is_dir():
        shutil.rmtree(dest, ignore_errors=True)
        # A running Windows executable cannot be deleted in-place; schedule its
        # removal on reboot so no leftover file remains in the install folder.
        if getattr(sys, "frozen", False) and os.name == "nt":
            try:
                ctypes.windll.kernel32.MoveFileExW(str(Path(sys.executable)), None, 4)
            except Exception:
                pass
        try:
            (dest / "Water-Uninstall.exe").unlink(missing_ok=True)
            os.rmdir(dest)
        except OSError:
            pass
        log(f"Removed {dest}")


# --- GUI wizard ------------------------------------------------------------
class SetupGUI:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(f"{APP} {VERSION} - Setup")
        self.root.geometry("640x560")
        self.root.resizable(False, False)
        self.root.configure(bg=BG)
        self.dest = StringVar(value=default_dir())
        self.vars = {key: BooleanVar(value=default) for key, _, default in OPTIONS}
        self._style()
        self._chrome()
        self.page = 0
        self._render()

    def _style(self):
        s = ttk.Style(self.root)
        s.theme_use("clam")
        s.configure(".", background=BG, foreground=TEXT, font=(FONT, 10))
        s.configure("TFrame", background=BG)
        s.configure("Card.TFrame", background=SURFACE)
        s.configure("TLabel", background=BG, foreground=TEXT, font=(FONT, 10))
        s.configure("Card.TLabel", background=SURFACE, foreground=TEXT, font=(FONT, 10))
        s.configure("Muted.TLabel", background=SURFACE, foreground=MUTED, font=(FONT, 9))
        s.configure("Title.TLabel", background=SURFACE, foreground=TEXT, font=(FONT, 20, "bold"))
        s.configure("Sub.TLabel", background=SURFACE, foreground=MUTED, font=(FONT, 10))
        s.configure("Accent.TLabel", background=BG, foreground=ACCENT, font=(FONT, 10, "bold"))
        s.configure("TEntry", fieldbackground="#1C2430", foreground=TEXT, insertcolor=TEXT,
                    borderwidth=1, relief="flat", padding=6)
        s.configure("TCheckbutton", background=SURFACE, foreground=TEXT, font=(FONT, 10))
        s.map("TCheckbutton", indicatorcolor=[("selected", ACCENT)])
        s.configure("Primary.TButton", background=ACCENT, foreground="#071019", borderwidth=0,
                    relief="flat", padding=(18, 9), font=(FONT, 10, "bold"))
        s.configure("Ghost.TButton", background="#1C2430", foreground=TEXT, borderwidth=0,
                    relief="flat", padding=(12, 8), font=(FONT, 9))
        s.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor="#1C2430",
                    thickness=8, borderwidth=0)

    def _chrome(self):
        head = tk.Frame(self.root, bg=SURFACE, height=96)
        head.pack(fill="x", side="top")
        c = tk.Canvas(head, width=48, height=48, bg=SURFACE, highlightthickness=0)
        c.pack(side="left", padx=(22, 12), pady=20)
        c.create_oval(7, 5, 41, 43, fill="#12384A", outline=ACCENT, width=2)
        c.create_polygon(24, 3, 14, 22, 34, 22, fill=ACCENT2, outline=ACCENT)
        c.create_text(24, 31, text="WT", fill=TEXT, font=(FONT, 12, "bold"))
        box = tk.Frame(head, bg=SURFACE)
        box.pack(side="left")
        tk.Label(box, text=f"{APP} Setup", bg=SURFACE, fg=TEXT,
                 font=(FONT, 19, "bold")).pack(anchor="w")
        tk.Label(box, text=f"Version {VERSION}  |  Compiler & WT Semantic Decompiler",
                 bg=SURFACE, fg=MUTED, font=(FONT, 9)).pack(anchor="w")
        self.body = tk.Frame(self.root, bg=BG)
        self.body.pack(fill="both", expand=True, padx=22, pady=18)
        self.foot = tk.Frame(self.root, bg=SURFACE, height=60)
        self.foot.pack(fill="x", side="bottom")
        self.foot.pack_propagate(False)
        self.next_btn = ttk.Button(self.foot, text="Next >", style="Primary.TButton",
                                   command=self._next)
        self.next_btn.pack(side="right", padx=22, pady=14)
        self.back_btn = ttk.Button(self.foot, text="< Back", style="Ghost.TButton",
                                   command=self._back)
        self.back_btn.pack(side="right", pady=14)

    def _card(self, parent, title):
        outer = tk.Frame(parent, bg=BORDER, padx=1, pady=1)
        outer.pack(fill="both", expand=True)
        inner = tk.Frame(outer, bg=SURFACE)
        inner.pack(fill="both", expand=True)
        tk.Label(inner, text=title, bg=SURFACE, fg=ACCENT,
                 font=(FONT, 12, "bold")).pack(anchor="w", padx=20, pady=(18, 8))
        return inner

    def _render(self):
        for w in list(self.body.winfo_children()):
            w.destroy()
        self.back_btn.configure(state="disabled" if self.page == 0 else "normal")
        self.next_btn.configure(text="Install" if self.page == 2 else
                                "Finish" if self.page == 4 else "Next >")
        if self.page == 0:
            c = self._card(self.body, "Welcome to Water Setup")
            tk.Label(c, text="Water - Compiler + WT Semantic Decompilation Engine",
                     bg=SURFACE, fg=TEXT, font=(FONT, 13, "bold")).pack(anchor="w", padx=20)
            tk.Label(c, text=(
                "This setup installs the Water desktop GUI, command-line tool, examples\n"
                "and optional Windows integrations.\n\n"
                "  * 28 built-in language dialects + 56 native toolchains\n"
                "  * WT decompilation: structured, clean, zero-goto output\n"
                "  * Installs for the current user - administrator rights not required\n\n"
                "Click Next to choose the destination folder and components."),
                bg=SURFACE, fg=MUTED, font=(FONT, 10), justify="left").pack(anchor="w", padx=20, pady=14)
        elif self.page == 1:
            c = self._card(self.body, "Choose install location")
            row = tk.Frame(c, bg=SURFACE)
            row.pack(fill="x", padx=20, pady=10)
            tk.Entry(row, textvariable=self.dest, bg="#1C2430", fg=TEXT,
                     insertbackground=ACCENT, relief="flat").pack(side="left", fill="x", expand=True, ipady=7, padx=(0, 8))
            ttk.Button(row, text="Browse...", style="Ghost.TButton",
                       command=self._browse).pack(side="right")
            tk.Label(c, text="Required space: about 25 MB (Water.exe + water.exe + examples)",
                     bg=SURFACE, fg=MUTED, font=(FONT, 9)).pack(anchor="w", padx=20)
        elif self.page == 2:
            c = self._card(self.body, "Choose additional tasks")
            tk.Label(c, text="Select the Windows integrations you want:",
                     bg=SURFACE, fg=MUTED, font=(FONT, 9)).pack(anchor="w", padx=20)
            for key, label, _ in OPTIONS:
                ttk.Checkbutton(c, text=label, variable=self.vars[key]).pack(
                    anchor="w", padx=22, pady=6)
        elif self.page == 3:
            c = self._card(self.body, "Installing Water")
            self.progress = ttk.Progressbar(c, orient="horizontal", mode="determinate", maximum=100)
            self.progress.pack(fill="x", padx=20, pady=(6, 12))
            self.log_text = tk.Text(c, height=12, bg="#1C2430", fg=TEXT, font=("Consolas", 9),
                                    relief="flat", padx=12, pady=10)
            self.log_text.pack(fill="both", expand=True, padx=20, pady=(0, 18))
            self.next_btn.configure(state="disabled")
            self.back_btn.configure(state="disabled")
            self.root.after(100, self._do_install)
        else:
            c = self._card(self.body, "Setup complete")
            applied = ", ".join(label for key, label, _ in OPTIONS if self.vars[key].get())
            tk.Label(c, text=f"Water {VERSION} has been installed to:\n{self.dest.get()}",
                     bg=SURFACE, fg=SUCCESS, font=(FONT, 11, "bold"),
                     justify="left").pack(anchor="w", padx=20, pady=10)
            tk.Label(c, text=f"Enabled: {applied or 'files only'}", bg=SURFACE, fg=MUTED,
                     font=(FONT, 9), wraplength=540, justify="left").pack(anchor="w", padx=20)
            tk.Label(c, text="You can uninstall Water from Windows Settings > Apps at any time.",
                     bg=SURFACE, fg=MUTED, font=(FONT, 9)).pack(anchor="w", padx=20, pady=18)

    def _browse(self):
        p = filedialog.askdirectory(title="Select install folder", initialdir=self.dest.get())
        if p:
            self.dest.set(p)

    def _log(self, msg: str):
        if hasattr(self, "log_text"):
            self.log_text.insert("end", msg + "\n")
            self.log_text.see("end")
            self.root.update_idletasks()

    def _do_install(self):
        try:
            opts = {k: v.get() for k, v in self.vars.items()}
            install(Path(self.dest.get()), opts, self._log)
            if hasattr(self, "progress"):
                self.progress["value"] = 100
            self._log("Done.")
            self.page = 4
            self._render()
        except Exception as exc:
            messagebox.showerror("Water Setup", f"Installation failed:\n{exc}")
            self.root.quit()

    def _next(self):
        if self.page < 3:
            self.page += 1
            self._render()

    def _back(self):
        if self.page > 0:
            self.page -= 1
            self._render()


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--uninstall" in args:
        dest = Path(args[args.index("--dir") + 1]) if "--dir" in args and args.index("--dir") + 1 < len(args) else Path(sys.executable).parent
        if "--silent" not in args:
            root = tk.Tk()
            root.withdraw()
            ok = messagebox.askyesno("Uninstall Water", f"Remove Water from\n{dest}?")
            root.destroy()
            if not ok:
                return 0
        uninstall(dest, print)
        return 0
    if "--install-to" in args:
        idx = args.index("--install-to")
        dest = Path(args[idx + 1])
        opts = {k: True for k, _, _ in OPTIONS}
        opts["launch"] = False
        install(dest, opts, print)
        return 0
    root = tk.Tk()
    SetupGUI(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
