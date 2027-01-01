"""Water command line interface."""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
from pathlib import Path

from . import __version__, bytecode as bc, vm
from .decomp import emit, traditional, wt
from .frontend import langs
from .frontend.compiler import compile_file, compile_source
from .verify import verify_module, verify_source


def _read(path: str) -> str:
    return Path(path).read_text(encoding="utf-8")


def _write(path: str, text: str) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(text.encode("utf-8") if isinstance(text, str) else text)


def cmd_compile(args: argparse.Namespace) -> int:
    lang = args.lang or langs.infer_language(args.source)
    src = Path(args.source)
    out = Path(args.out) if args.out else src.with_suffix(".wbc")

    if args.backend == "native":
        tc = langs.toolchain_for(lang)
        if tc is None:
            print(f"water: no native toolchain registered for '{lang}'", file=sys.stderr)
            return 2
        exe = langs.executable_available(tc.cmd)
        if not exe:
            print(f"water: native compiler '{tc.cmd.split()[0]}' for {tc.name} is not installed", file=sys.stderr)
            print(f"water: tip: use --backend wvm to compile with Water's built-in compiler", file=sys.stderr)
            return 3
        cmd = tc.cmd.format(src=str(src), out=str(out), outdir=str(out.parent))
        print(f"water: [{tc.name}] {cmd}")
        # Plain whitespace split preserves Windows backslash paths (shlex eats them)
        r = subprocess.run(cmd.split(), capture_output=True, text=True)
        if r.stdout:
            print(r.stdout.rstrip())
        if r.stderr:
            print(r.stderr.rstrip(), file=sys.stderr)
        if r.returncode != 0:
            return r.returncode
        if not args.no_ir:
            mod = compile_file(str(src), language=lang, strip_symbols=args.strip)
            ir_path = src.with_suffix(".wbc")
            _write(str(ir_path), bc.dumps(mod))
            print(f"water: WT sidecar IR -> {ir_path}  (for high-fidelity decompilation)")
        print(f"water: native artefact -> {out}")
        return 0

    mod = compile_file(str(src), language=lang, strip_symbols=args.strip)
    raw = bc.dumps(mod)
    _write(str(out), raw)
    print(f"water: compiled {tc_name(lang)} -> {out}  "
          f"({len(raw)} bytes, {len(mod.functions)} functions, "
          f"{'stripped' if args.strip else 'symbols'})")
    return 0


def tc_name(lang: str) -> str:
    d = langs.dialect_for(lang)
    return d.name if d.id != "water" or lang == "water" else lang


def cmd_decompile(args: argparse.Namespace) -> int:
    mod = bc.loads(Path(args.file).read_bytes())
    if args.mode == "traditional":
        res = traditional.decompile_traditional(mod)
        text = res.code
        stats = res.metrics
    else:
        text = emit.Emitter(args.target).emit(mod)
        analyses = wt.decompile_wt(mod)
        stats = {
            "lines": len(text.splitlines()),
            "temps": 0,
            "gotos": 0,
            "structures": sum(1 for a in analyses for s in wt._iter_stmts(a.body)
                              if isinstance(s, (emit.A.If, emit.A.While, emit.A.ForRange, emit.A.ForC))),
            "for_loops": sum(a.for_loops for a in analyses),
            "phis_recovered": sum(a.phis for a in analyses),
            "copies_eliminated": sum(a.copies_eliminated for a in analyses),
            "dead_stores_eliminated": sum(a.dead_stores for a in analyses),
            "confidence": min((a.confidence for a in analyses), default=1.0),
        }
    if args.out:
        _write(args.out, text)
        print(f"water: [{args.mode} -> {args.target if args.mode == 'wt' else 'goto-C'}] -> {args.out}")
        print("water: " + " | ".join(f"{k}={v}" for k, v in stats.items()))
    else:
        sys.stdout.write(text)
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    mod = bc.loads(Path(args.file).read_bytes())
    c = emit.compare(mod, args.target)
    if args.json:
        print(json.dumps({"traditional": c["traditional"], "wt": c["wt"],
                          "line_reduction_pct": c["line_reduction_pct"]}, indent=2))
        return 0
    t, w = c["traditional"], c["wt"]
    print("+------------------------------+------------+------------+")
    print("| metric                       | traditional| WT         |")
    print("+------------------------------+------------+------------+")
    for label, k in [("lines of code", "lines"), ("numbered temporaries", "temps"),
                     ("goto statements", "gotos"), ("redundant copies", "redundant_copies"),
                     ("structured blocks", "structures")]:
        print(f"| {label:<28} | {t.get(k, 0):>10} | {w.get(k, 0):>10} |")
    print("+------------------------------+------------+------------+")
    print(f"  WT reduces code volume by {c['line_reduction_pct']}%  |  "
          f"for-loops recovered: {w['for_loops']}  |  "
          f"SSA phis resolved: {w['phis_recovered']}  |  "
          f"confidence: {w['confidence']:.0%}")
    if args.show_code:
        print("\n--- TRADITIONAL (goto soup) ---")
        print(c["traditional_code"])
        print(f"--- WT ({args.target}) ---")
        print(c["code"])
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    mod = bc.loads(Path(args.file).read_bytes())
    values = []
    for a in args.args:
        try:
            values.append(json.loads(a))
        except Exception:
            values.append(a)
    ret = vm.run(mod, args.entry, values)
    print(f"water: return -> {ret!r}")
    return 0


def cmd_disasm(args: argparse.Namespace) -> int:
    mod = bc.loads(Path(args.file).read_bytes())
    print(bc.disassemble(mod))
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    src = _read(args.source)
    lang = args.lang or langs.infer_language(args.source)
    values = []
    for a in args.args:
        try:
            values.append(json.loads(a))
        except Exception:
            values.append(a)
    res = verify_source(src, lang, args.target, values)
    print(f"water: round-trip ({lang} -> stripped WBC -> WT/{args.target} -> recompile)")
    print(f"  semantic equivalence : {'PASS' if res.ok else 'FAIL'}")
    print(f"  stdout identical     : {res.original_output == res.recovered_output}")
    print(f"  return value         : {res.original_return!r} == {res.recovered_return!r}")
    print(f"  lines                : traditional={res.comparison['traditional']['lines']} "
          f"WT={res.comparison['wt']['lines']} "
          f"(-{res.comparison['line_reduction_pct']}%)")
    print(f"  temps / gotos        : traditional="
          f"{res.comparison['traditional']['temps']}/{res.comparison['traditional']['gotos']} "
          f"WT={res.comparison['wt']['temps']}/{res.comparison['wt']['gotos']}")
    if not res.ok:
        print("  original stdout:", repr(res.original_output))
        print("  recovered stdout:", repr(res.recovered_output))
        return 1
    if args.show_code:
        print("\n" + res.decompiled)
    return 0


def cmd_langs(args: argparse.Namespace) -> int:
    print(f"Water v{__version__} - {len(langs.DIALECTS)} built-in syntax dialects, "
          f"{len(langs.TOOLCHAINS)} registered toolchains\n")
    print("DIALECTS (compile to WBC and run on Water VM, full WT decompilation):")
    print("  " + ", ".join(sorted(langs.DIALECTS)))
    print(f"\nNATIVE TOOLCHAINS ({len(langs.available_toolchains())} available on this machine):")
    for t in langs.TOOLCHAINS.values():
        if t.lang == "water":
            continue
        ok = langs.executable_available(t.cmd)
        if args.native_only and not ok:
            continue
        mark = "OK  " if ok else "    "
        print(f"  {mark}{t.lang:<14} {t.name:<24} {t.kind:<12} {t.cmd.split()[0]}")
    return 0


def cmd_wt_info(args: argparse.Namespace) -> int:
    print(f"""WT Decompilation Engine - Water v{__version__}

WT is not a linear sweep with cleanup. It is a seven-stage semantic lifting
pipeline that reconstructs the *intent* of the program from stripped bytecode:

  1. CFG + Dominators + Post-dominators + Natural Loops
     Reducibility and loop-nesting structure are established before any code is
     emitted; unreachable bytes never pollute the result.
  2. Symbolic Stack Abstract Interpretation (fixpoint)
     The operand stack is evaluated into expression DAGs instead of numbered
     temporaries. Merge points produce SSA Phi nodes; short-circuit diamonds
     (JMP_IF_*_KEEP) fold directly into `a and b` / `a or b`.
  3. SSA Propagation + Dead-Store Elimination
     Immutable Snapshot values allow sound copy/constant propagation across
     reassignments; redundant stores, identity operations and dead temps vanish.
  4. Induction Variable & Loop Trip-Count Recovery
     `i = start; while i < bound: ...; i += step` becomes
     `for i in range(start, bound, step)`.
  5. Dominance-Based Structural Analysis
     If/else, elif chains, while and for structures are recovered recursively
     using immediate post-dominators, with goto only as irreducible fallback.
  6. Type & Signature Inference
     Literal/opcode signatures recover parameter and return types even when
     debug symbols are stripped.
  7. Human-Centric Emission
     Idiomatic code in 7 targets with minimal parentheses and semantic names.

Traditional mode (--mode traditional) deliberately implements the classic
baseline: linear sweep, full temp spilling, expanded fused ops, flat gotos.
Comparing the two on the same .wbc is a reproducible quality benchmark.
""")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="water", description="Water - compiler + WT decompilation engine")
    p.add_argument("-V", "--version", action="version", version=f"Water {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    c = sub.add_parser("compile", help="compile source to WBC bytecode or native artefact")
    c.add_argument("source")
    c.add_argument("-o", "--out")
    c.add_argument("-l", "--lang")
    c.add_argument("--backend", choices=("wvm", "native"), default="wvm")
    c.add_argument("--strip", action="store_true", help="strip debug symbol names from .wbc")
    c.add_argument("--no-ir", action="store_true", help="do not emit .wbc sidecar in native mode")
    c.set_defaults(func=cmd_compile)

    d = sub.add_parser("decompile", help="decompile .wbc using traditional or WT engine")
    d.add_argument("file")
    d.add_argument("--mode", choices=("wt", "traditional"), default="wt")
    d.add_argument("-t", "--target", choices=emit.TARGETS, default="python")
    d.add_argument("-o", "--out")
    d.set_defaults(func=cmd_decompile)

    b = sub.add_parser("compare", help="compare traditional vs WT decompilation quality")
    b.add_argument("file")
    b.add_argument("-t", "--target", choices=emit.TARGETS, default="python")
    b.add_argument("--json", action="store_true")
    b.add_argument("--show-code", action="store_true")
    b.set_defaults(func=cmd_compare)

    r = sub.add_parser("run", help="execute .wbc on the Water VM")
    r.add_argument("file")
    r.add_argument("--entry", default="main")
    r.add_argument("args", nargs="*")
    r.set_defaults(func=cmd_run)

    da = sub.add_parser("disasm", help="disassemble .wbc")
    da.add_argument("file")
    da.set_defaults(func=cmd_disasm)

    v = sub.add_parser("verify", help="compile -> strip -> WT decompile -> recompile -> compare outputs")
    v.add_argument("source")
    v.add_argument("-l", "--lang")
    v.add_argument("-t", "--target", choices=("water", "python", "javascript"), default="water")
    v.add_argument("--show-code", action="store_true")
    v.add_argument("args", nargs="*")
    v.set_defaults(func=cmd_verify)

    l = sub.add_parser("langs", help="list supported dialects and toolchains")
    l.add_argument("--native-only", action="store_true")
    l.set_defaults(func=cmd_langs)

    w = sub.add_parser("wt-info", help="explain the WT decompilation pipeline")
    w.set_defaults(func=cmd_wt_info)
    return p


def interactive() -> int:
    """Double-click / no-argument launcher: stays open until the user quits."""
    parser = build_parser()
    while True:
        print("=" * 60)
        print(f"  Water {__version__} - Compiler + WT Semantic Decompiler")
        print("=" * 60)
        print("  1  Compile source -> .wbc (stripped)")
        print("  2  Compare traditional vs WT on a .wbc")
        print("  3  Verify round-trip equivalence on a source file")
        print("  4  WT decompile a .wbc to Python")
        print("  5  Traditional decompile a .wbc (goto soup)")
        print("  6  Run a .wbc on the Water VM")
        print("  7  Disassemble a .wbc")
        print("  8  List supported languages / toolchains")
        print("  9  Explain the WT pipeline")
        print("  0  Exit")
        print()
        try:
            choice = input("Select [0-9]: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if choice == "0":
            return 0
        menu = {
            "1": ("compile", "Source file path: "),
            "2": ("compare", ".wbc file path: "),
            "3": ("verify", "Source file path: "),
            "4": ("decompile", ".wbc file path: "),
            "5": ("decompile", ".wbc file path: "),
            "6": ("run", ".wbc file path: "),
            "7": ("disasm", ".wbc file path: "),
            "8": ("langs", None),
            "9": ("wt-info", None),
        }
        if choice not in menu:
            print("Invalid choice.\n")
            continue
        cmd, prompt = menu[choice]
        argv = [cmd]
        if prompt:
            try:
                target = input(prompt).strip().strip('"')
            except (EOFError, KeyboardInterrupt):
                print()
                return 0
            if not target:
                print("No file entered.\n")
                continue
            argv.append(target)
            if choice == "1":
                argv += ["--strip"]
            elif choice == "4":
                argv += ["--mode", "wt", "--target", "python"]
            elif choice == "5":
                argv += ["--mode", "traditional"]
        try:
            args = parser.parse_args(argv)
            args.func(args)
        except (bc.WaterError, vm.WaterRuntimeError, ValueError, OSError, SystemExit) as exc:
            print(f"water: error: {exc}")
        print()
        if sys.stdin.isatty():
            try:
                input("Press Enter to continue...")
            except (EOFError, KeyboardInterrupt):
                return 0


def main(argv: list[str] | None = None) -> int:
    passed = list(sys.argv[1:] if argv is None else argv)
    if passed and passed[0] == "--gui":
        from .gui import main as gui_main
        return gui_main(passed[1:])
    if not passed and sys.stdin.isatty():
        return interactive()
    parser = build_parser()
    if not passed:
        parser.print_help()
        return 0
    try:
        args = parser.parse_args(passed)
        code = args.func(args)
        # Keep the console visible when a frozen exe was double-clicked with a
        # file dragged onto it, or when it exited with an error.
        if getattr(sys, "frozen", False) and sys.stdin.isatty() and (
                len(passed) == 1 or code != 0):
            try:
                input("\nPress Enter to exit...")
            except (EOFError, KeyboardInterrupt):
                pass
        return code
    except (bc.WaterError, vm.WaterRuntimeError, ValueError, OSError) as exc:
        print(f"water: error: {exc}", file=sys.stderr)
        if getattr(sys, "frozen", False) and sys.stdin.isatty():
            try:
                input("\nPress Enter to exit...")
            except (EOFError, KeyboardInterrupt):
                pass
        return 1
