# Water

> **编译只是附加项，反编译才是本体。**
> A multi-language compiler whose real purpose is **WT** — a semantic decompilation engine that turns stripped bytecode into clean, structured, human-readable source.

Water compiles source in **28 built-in syntax dialects** into a compact, semantics-transparent bytecode (**WBC v1**), runs it on the Water VM, orchestrates **56 external native toolchains**, and — most importantly — decompiles bytecode back to source in two distinct modes:

| | Traditional mode | **WT mode** |
|---|---|---|
| Algorithm | linear sweep + full temp spilling | 7-stage semantic lifting pipeline |
| Stack values | `v0`, `v1`, `v2`, … for every push/pop | symbolic expression DAGs |
| Control flow | labels + `goto` for every edge | `if`/`elif`/`else`, `for`, `while` |
| Data flow | none | SSA snapshots, Phi reduction, copy/constant propagation, dead-store elimination |
| Idioms | expanded micro-ops | `for i in range(...)`, `x += e`, `a and b`, `a or b` |
| Types | `int v0, v1, ...` for everything | inferred parameter/return/local types |
| Output | ~2–3× source size, unreadable | close to original source |

Example on `examples/fibonacci.water` (compiled with **stripped symbols**):

```
┌──────────────────────────────┬────────────┬────────────┐
│ metric                       │ traditional│ WT         │
├──────────────────────────────┼────────────┼────────────┤
│ lines of code                │         76 │         26 │
│ numbered temporaries         │         38 │          0 │
│ goto statements              │          5 │          0 │
│ redundant copies             │         24 │          0 │
│ structured blocks            │          0 │          2 │
└──────────────────────────────┴────────────┴────────────┘
  WT reduces code volume by 65.8% | for-loops recovered: 1 | confidence: 98%
```

WT output (Python target, stripped input):

```python
def fib(loc_0):
    loc_1 = 0
    loc_2 = 1
    for i in range(0, loc_0):
        loc_4 = loc_1 + loc_2
        loc_1 = loc_2
        loc_2 = loc_4
    return loc_1

def check(loc_0):
    loc_1 = loc_0 > 0 and loc_0 < 50
    if loc_1:
        print("in range")
    return loc_1

def main():
    print(fib(10))
    check(10)
```

Traditional output for the same function is 76 lines of `v0 = 0; loc_1 = v0; ... goto L_0006; ...`.

---

## Windows GUI + Setup installer (recommended)

Download **`Water-Setup.exe`** from the [v1.1.0 Release](https://github.com/LinYS-EternalMoment/Water/releases/tag/v1.1.0):

```
https://github.com/LinYS-EternalMoment/Water/releases/download/v1.1.0/Water-Setup.exe
```

The installer lets you choose the install folder and tick optional integrations:

- Create desktop shortcut
- Create Start Menu folder (`Water` GUI + CLI)
- Add right-click menu entries (`Decompile with Water WT` / `Compile with Water`)
- Associate `.wbc` files with Water GUI
- Add install folder to user `PATH` (with a `water` command shim)
- Create Windows registry uninstall entry (Add / Remove Programs)
- Launch Water after installation

No administrator rights required (installs per user, defaults to `%LOCALAPPDATA%\Water`).
Uninstalling is handled by `Water-Uninstall.exe` installed alongside the app.

### Desktop GUI (`Water.exe`)

A dark-themed tkinter desktop application with 9 views: **WT Decompile**, **Traditional**,
**Compare** (side-by-side), **Compile**, **Verify**, **Run VM**, **Disassembler**,
**Languages** and **About WT**. It includes syntax-highlighted code with line numbers,
target-language chips (Python/C/JS/Rust/Go/Java/Water), live quality metric cards and
file association support (pass a file path to open it directly).

### Portable executables (no Python required)

| File | Description |
|---|---|
| `Water-Setup.exe` | Full installer with option checkboxes (38 MB) |
| `Water.exe` | Portable GUI (12 MB) |
| `water-cli.exe` | Portable command-line tool (8.1 MB) |

```bat
water-cli.exe --version
water-cli.exe --gui
water-cli.exe compile examples\fibonacci.water --strip -o fib.wbc
water-cli.exe verify examples\fibonacci.water
water-cli.exe compare fib.wbc
water-cli.exe decompile fib.wbc --mode wt --target python
```

> The earlier [v1.0.0 Release](https://github.com/LinYS-EternalMoment/Water/releases/tag/v1.0.0)
> still hosts the CLI under the name `water.exe`. GitHub treats filenames
> case-insensitively within a release, so v1.1.0 names the CLI `water-cli.exe`
> alongside the GUI `Water.exe`.

In the source checkout, `water.bat` (CLI passthrough) and `run.bat` (interactive menu)
are also provided for double-click use. Rebuild commands:

```bat
python -m PyInstaller --onefile --windowed --collect-submodules water gui_entry.py
python -m PyInstaller --onefile --console --collect-submodules water water_entry.py
python -m PyInstaller --onefile --windowed --collect-submodules water --add-data "...\gui;gui" --add-data "...\cli;cli" setup_entry.py
```

## Quick start

```bash
# Compile any supported dialect to Water bytecode
python -m water compile examples/fibonacci.water --strip -o fib.wbc

# Execute on the Water VM
python -m water run fib.wbc

# Decompile with WT to any of 7 target languages
python -m water decompile fib.wbc --mode wt --target python
python -m water decompile fib.wbc --mode wt --target c
python -m water decompile fib.wbc --mode wt --target rust

# Decompile with the traditional baseline
python -m water decompile fib.wbc --mode traditional

# Compare both engines quantitatively
python -m water compare fib.wbc --show-code

# Prove accuracy: compile -> strip -> WT decompile -> recompile -> run both
python -m water verify examples/factorial.py

# Inspect the ISA and supported languages
python -m water disasm fib.wbc
python -m water langs
python -m water wt-info
```

Install as a console script with `pip install -e .` to invoke `water` directly.

---

## What WT actually does

WT is a research-driven alternative to naive decompilation, built on classic
results in structural analysis, SSA construction and symbolic execution — plus
Water-specific idiom recognition made possible by its transparent stack ISA.

1. **CFG + Dominator / Post-dominator / Natural-loop analysis** (`water/decomp/cfg.py`)
   Basic blocks, reachability, dominator tree, immediate post-dominators and
   natural loops are computed before emitting a single line of source. Dead
   bytes and unreachable code never pollute the output.

2. **Symbolic stack abstract interpretation with fixpoint Phi merging** (`water/decomp/wt.py`)
   Instead of spilling the operand stack to `vN`, each stack slot holds an
   expression DAG (`Const`, `Snapshot`, `Bin`, `Un`, `Call`, `Index`, `Phi`).
   Join points merge incoming symbolic stacks and local environments to SSA
   Phi nodes until a fixpoint is reached.

3. **Short-circuit diamond folding**
   `JMP_IF_FALSE_KEEP` / `JMP_IF_TRUE_KEEP` carry the tested value along the
   taken edge and consume it on fallthrough. WT recognizes the resulting
   two-edge diamond and folds its stack Phi directly into `a and b` / `a or b`,
   then collapses the diamond into a straight-line region for structuring.

4. **SSA propagation & dead-store elimination** (`water/decomp/expr.py`)
   Immutable `Snapshot` values make copy propagation sound across reassignments;
   constant folding, algebraic identities (`x + 0`, `x * 1`, `not not x`, …),
   redundant self-assignment removal and fused `+=` recovery remove compiler
   scaffolding without changing semantics.

5. **Induction-variable & trip-count recognition**
   `i = start; while i < bound: ...; i += step` is lifted into
   `for i in range(start, bound, step)` (or target-native `for` syntax), and the
   redundant initial assignment is absorbed into the loop header.

6. **Dominance-based structural analysis**
   Recursive region structuring using immediate post-dominators reconstructs
   `if` / `elif` / `else`, `while`, `for` and early returns. `goto` appears only
   as a fallback for genuinely irreducible control flow — and never for
   structured Water bytecode.

7. **Type & signature inference + human-centric emission** (`water/decomp/emit.py`)
   Types are inferred from literals and opcode signatures even on stripped
   bytecode. Emission supports **Python, C, JavaScript, Rust, Go, Java, Water**
   with inferred declarations, minimal parentheses and semantic loop names.

### Semantic verification (`water/verify.py`)

`water verify` compiles source, **strips all debug symbols**, runs WT
decompilation, recompiles the recovered source and executes both programs on
identical inputs, comparing stdout and return values. This turns "looks cleaner"
into a reproducible correctness check, and is run over every example in the
test suite.

---

## Architecture

```
water/
  bytecode.py          WBC v1 ISA (50 opcodes), binary codec, disassembler
  vm.py                reference stack VM + builtin library
  cli.py               compile / decompile / compare / run / disasm / verify / langs / wt-info
  verify.py            stripped round-trip semantic equivalence harness
  frontend/
    langs.py           28 syntax dialects + 56 external toolchain adapters
    lexer.py           universal lexer (braces / indentation / end blocks)
    ast_nodes.py       language-independent AST
    parser.py          Pratt expression + recursive-descent statement parser
    compiler.py        AST -> WIR stack code -> WBC module
  decomp/
    cfg.py             CFG, dominators, post-dominators, natural loops
    expr.py            symbolic expression IR, simplifier, substitution
    traditional.py     classic linear-sweep temp-spill baseline
    wt.py              WT 7-stage semantic lifting pipeline
    emit.py            multi-target clean code emission + telemetry
tests/test_water.py    11 unit & end-to-end tests
examples/              cross-language examples
```

### WBC v1 binary format

```
magic       8 bytes  "WATERBC1"
version     u16      1
flags       u16      bit0 = debug symbols present
sections    repeated [4-byte tag][u32 length][payload]
  CONS  constant pool (int64 / float64 / utf8 str / bool / null)
  CODE  function table (name_idx, nparams, nlocals, code_len, code bytes)
  SYMB  optional local/parameter name hints
  META  key/value metadata
```

Fixed-size instructions (1, 3 or 5 bytes) with explicit stack effects make both
linear sweep and symbolic abstract interpretation straightforward.

---

## Scope and honesty

* WT operates on **WBC bytecode** — Water's own compiled output, produced either
  by water's built-in multi-dialect frontend or as a `.wbc` sidecar alongside a
  native toolchain build (`--backend native`). It is *not* a magic decompiler for
  arbitrary x86/ARM ELF/PE binaries; machine-code lifting would require an
  architecture frontend (which can be plugged into the same `CFG -> symbolic ->
  structural` pipeline).
* Compilation across dialects targets a **shared semantic subset** (functions,
  locals, arithmetic, if/elif/else, while/for, arrays, builtins). Dialect-specific
  stdlibs and OO constructs are outside this subset. `--backend native` delegates
  to the real installed compiler for full language semantics.
* WT was designed and implemented from scratch for this project; its novelty is
  the combination of short-circuit diamond Phi folding, sound immutable-snapshot
  propagation, loop-trip-count reconstruction and dominance-based structuring
  over a semantics-transparent stack ISA, with an automated round-trip accuracy
  proof.

---

## Tests

```bash
python -m unittest discover -s tests -v
```

All 11 tests cover the codec/VM, multi-dialect compilation, WT vs traditional
metrics, semantic round-trip equivalence on all examples, short-circuit and
for-loop recovery, elif chains, multi-target emission and type inference.

## License

MIT — see [LICENSE](LICENSE).
