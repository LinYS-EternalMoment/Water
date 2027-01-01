"""Language profiles and native toolchain registry for Water.

Two independent notions of "language support" live here:

* **Dialects** are parsed by Water itself into WBC bytecode and executed on the
  Water VM. Every dialect gets full WT decompilation with zero external setup.
* **Toolchains** are external compilers Water can orchestrate (`--backend
  native`). Water emits a `.wbc` sidecar alongside the native artefact so WT
  decompilation stays lossless even when the host compiler is used.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Dialect:
    id: str
    name: str
    ext: str
    block: str = "braces"                 # braces | indent | end
    func_kw: tuple[str, ...] = ("fn", "func", "function", "def", "fun", "sub", "proc")
    var_kw: tuple[str, ...] = ("let", "var", "const", "local", "int", "float",
                               "double", "str", "string", "bool", "auto", "val", "mut", "i32", "i64", "f64")
    ret_kw: tuple[str, ...] = ("return", "ret")
    true_kw: tuple[str, ...] = ("true", "True", "TRUE")
    false_kw: tuple[str, ...] = ("false", "False", "FALSE")
    null_kw: tuple[str, ...] = ("null", "None", "nil", "NULL", "undefined")
    and_kw: tuple[str, ...] = ("and", "&&")
    or_kw: tuple[str, ...] = ("or", "||")
    not_kw: tuple[str, ...] = ("not", "!")
    elif_kw: tuple[str, ...] = ("elif", "else if", "elseif")
    end_kw: tuple[str, ...] = ("end", "fi", "done")
    hash_comment: bool = False
    dash_comment: bool = False
    print_name: str = "print"
    println_name: str = "println"
    c_type_funcs: bool = False             # `int add(int a, int b) {`
    colon_blocks: bool = False             # `def f():` / `if x:`


def _d(id_: str, name: str, ext: str, **kw) -> Dialect:
    return Dialect(id_, name, ext, **kw)


DIALECTS: dict[str, Dialect] = {
    "water": _d("water", "Water", ".water", hash_comment=True, dash_comment=True),
    "c": _d("c", "C", ".c", c_type_funcs=True),
    "cpp": _d("cpp", "C++", ".cpp", c_type_funcs=True),
    "cxx": _d("cxx", "C++ (alt)", ".cc", c_type_funcs=True),
    "java": _d("java", "Java", ".java", c_type_funcs=True),
    "csharp": _d("csharp", "C#", ".cs", c_type_funcs=True),
    "javascript": _d("javascript", "JavaScript", ".js", println_name="console.log"),
    "js": _d("js", "JavaScript (alt)", ".mjs", println_name="console.log"),
    "typescript": _d("typescript", "TypeScript", ".ts", println_name="console.log"),
    "ts": _d("ts", "TypeScript (alt)", ".tsx", println_name="console.log"),
    "go": _d("go", "Go", ".go", println_name="fmt.Println", print_name="fmt.Print"),
    "rust": _d("rust", "Rust", ".rs", println_name="println!"),
    "python": _d("python", "Python", ".py", block="indent", hash_comment=True,
                 colon_blocks=True, println_name="print"),
    "py": _d("py", "Python (alt)", ".py", block="indent", hash_comment=True,
             colon_blocks=True, println_name="print"),
    "lua": _d("lua", "Lua", ".lua", block="end", dash_comment=True,
              println_name="print"),
    "ruby": _d("ruby", "Ruby", ".rb", block="end", hash_comment=True,
               println_name="puts", true_kw=("true",), false_kw=("false",)),
    "swift": _d("swift", "Swift", ".swift", println_name="print"),
    "kotlin": _d("kotlin", "Kotlin", ".kt", println_name="println"),
    "php": _d("php", "PHP", ".php", hash_comment=True, dash_comment=True,
              func_kw=("function", "fn"), println_name="echo"),
    "scala": _d("scala", "Scala", ".scala", println_name="println"),
    "dart": _d("dart", "Dart", ".dart", println_name="print"),
    "zig": _d("zig", "Zig", ".zig", c_type_funcs=True, println_name="std.debug.print"),
    "nim": _d("nim", "Nim", ".nim", hash_comment=True, println_name="echo"),
    "julia": _d("julia", "Julia", ".jl", hash_comment=True,
                true_kw=("true",), false_kw=("false",), println_name="println"),
    "groovy": _d("groovy", "Groovy", ".groovy", c_type_funcs=True,
                 println_name="println"),
    "perl": _d("perl", "Perl", ".pl", hash_comment=True, println_name="print"),
    "r": _d("r", "R", ".r", hash_comment=True, println_name="cat",
            true_kw=("TRUE", "true"), false_kw=("FALSE", "false")),
    "elixir": _d("elixir", "Elixir", ".ex", hash_comment=True,
                 func_kw=("def", "defp"), println_name="IO.puts",
                 true_kw=("true",), false_kw=("false",)),
}


@dataclass(frozen=True)
class Toolchain:
    lang: str
    name: str
    ext: str
    kind: str                             # compiled | jvm | bytecode | interpreted
    cmd: str                              # template with {src} and {out}
    out_ext: str = ""
    note: str = ""


def _t(lang: str, name: str, ext: str, kind: str, cmd: str, out_ext: str = "", note: str = "") -> Toolchain:
    return Toolchain(lang, name, ext, kind, cmd, out_ext, note)


TOOLCHAINS: dict[str, Toolchain] = {t.lang: t for t in [
    _t("c", "C", ".c", "compiled", "gcc -O2 -std=c11 {src} -o {out}", ".exe"),
    _t("cpp", "C++", ".cpp", "compiled", "g++ -O2 -std=c++17 {src} -o {out}", ".exe"),
    _t("cxx", "C++", ".cc", "compiled", "g++ -O2 -std=c++17 {src} -o {out}", ".exe"),
    _t("objc", "Objective-C", ".m", "compiled", "clang {src} -o {out}", ".exe"),
    _t("rust", "Rust", ".rs", "compiled", "rustc -O {src} -o {out}", ".exe"),
    _t("go", "Go", ".go", "compiled", "go build -o {out} {src}", ".exe"),
    _t("zig", "Zig", ".zig", "compiled", "zig build-exe {src} -O ReleaseSafe -femit-bin={out}", ".exe"),
    _t("d", "D", ".d", "compiled", "dmd -O -of={out} {src}", ".exe"),
    _t("nim", "Nim", ".nim", "compiled", "nim c -d:release -o:{out} {src}", ".exe"),
    _t("crystal", "Crystal", ".cr", "compiled", "crystal build --release {src} -o {out}", ".exe"),
    _t("v", "V", ".v", "compiled", "v -o {out} {src}", ".exe"),
    _t("odin", "Odin", ".odin", "compiled", "odin build {src} -o:{out}", ".exe"),
    _t("haskell", "Haskell", ".hs", "compiled", "ghc -O2 -o {out} {src}", ".exe"),
    _t("ocaml", "OCaml", ".ml", "compiled", "ocamlopt -o {out} {src}", ".exe"),
    _t("fsharp", "F#", ".fs", "compiled", "fsc -o {out} {src}", ".exe"),
    _t("erlang", "Erlang", ".erl", "bytecode", "erlc -o {outdir} {src}", ".beam"),
    _t("lisp", "Common Lisp", ".lisp", "compiled", "sbcl --script {src}"),
    _t("scheme", "Scheme", ".scm", "interpreted", "guile {src}"),
    _t("clojure", "Clojure", ".clj", "jvm", "clojure -M {src}"),
    _t("scala", "Scala", ".scala", "jvm", "scalac -d {outdir} {src}"),
    _t("kotlin", "Kotlin", ".kt", "jvm", "kotlinc {src} -include-runtime -d {out}", ".jar"),
    _t("java", "Java", ".java", "jvm", "javac -d {outdir} {src}"),
    _t("csharp", "C#", ".cs", "jvm", "dotnet build {src}"),
    _t("swift", "Swift", ".swift", "compiled", "swiftc -O -o {out} {src}", ".exe"),
    _t("fortran", "Fortran", ".f90", "compiled", "gfortran -O2 {src} -o {out}", ".exe"),
    _t("ada", "Ada", ".adb", "compiled", "gnatmake -o {out} {src}", ".exe"),
    _t("pascal", "Pascal", ".pas", "compiled", "fpc -o{out} {src}", ".exe"),
    _t("cobol", "COBOL", ".cob", "compiled", "cobc -x -o {out} {src}", ".exe"),
    _t("cuda", "CUDA C", ".cu", "compiled", "nvcc -O2 {src} -o {out}", ".exe"),
    _t("opencl", "OpenCL C", ".cl", "compiled", "clang -x cl {src} -o {out}", ".exe"),
    _t("wasm", "WebAssembly (WAT)", ".wat", "bytecode", "wat2wasm {src} -o {out}", ".wasm"),
    _t("assembly", "x86-64 Assembly", ".asm", "compiled", "nasm -f win64 {src} -o {out}", ".obj"),
    _t("typescript", "TypeScript", ".ts", "bytecode", "tsc --outDir {outdir} {src}"),
    _t("javascript", "JavaScript", ".js", "interpreted", "node --check {src}"),
    _t("python", "Python", ".py", "bytecode", "python -m py_compile {src}"),
    _t("ruby", "Ruby", ".rb", "interpreted", "ruby -c {src}"),
    _t("php", "PHP", ".php", "interpreted", "php -l {src}"),
    _t("lua", "Lua", ".lua", "interpreted", "luac -o {out} {src}", ".luac"),
    _t("perl", "Perl", ".pl", "interpreted", "perl -c {src}"),
    _t("r", "R", ".r", "interpreted", "Rscript -e 'parse(\"{src}\")'"),
    _t("julia", "Julia", ".jl", "jit", "julia --compile=min {src}"),
    _t("bash", "Bash", ".sh", "interpreted", "bash -n {src}"),
    _t("powershell", "PowerShell", ".ps1", "interpreted", "pwsh -NoProfile -File {src}"),
    _t("elixir", "Elixir", ".ex", "bytecode", "elixirc -o {outdir} {src}"),
    _t("dart", "Dart", ".dart", "jit", "dart compile exe {src} -o {out}", ".exe"),
    _t("groovy", "Groovy", ".groovy", "jvm", "groovyc -d {outdir} {src}"),
    _t("matlab", "MATLAB / Octave", ".m", "interpreted", "octave --eval 'run(\"{src}\")'"),
    _t("prolog", "Prolog", ".pl", "interpreted", "swipl -q -t halt -s {src}"),
    _t("smalltalk", "Smalltalk", ".st", "interpreted", "gst {src}"),
    _t("tcl", "Tcl", ".tcl", "interpreted", "tclsh {src}"),
    _t("awk", "AWK", ".awk", "interpreted", "gawk -f {src}"),
    _t("solidity", "Solidity", ".sol", "bytecode", "solc --bin {src}"),
    _t("move", "Move", ".move", "bytecode", "move build --path {outdir}"),
    _t("gleam", "Gleam", ".gleam", "bytecode", "gleam build"),
    _t("mojo", "Mojo", ".🔥", "compiled", "mojo build {src} -o {out}", ".exe"),
    _t("water", "Water (native VM)", ".water", "water", "water run {src}"),
]}


def infer_language(path: str | Path) -> str:
    suffix = Path(path).suffix.lower()
    for d in DIALECTS.values():
        if d.ext == suffix:
            return d.id
    for t in TOOLCHAINS.values():
        if t.ext == suffix:
            return t.lang
    return "water"


def toolchain_for(lang: str) -> Toolchain | None:
    lang = lang.lower()
    if lang in TOOLCHAINS:
        return TOOLCHAINS[lang]
    for t in TOOLCHAINS.values():
        if t.name.lower() == lang:
            return t
    return None


def dialect_for(lang: str) -> Dialect:
    lang = lang.lower()
    if lang in DIALECTS:
        return DIALECTS[lang]
    for d in DIALECTS.values():
        if d.name.lower() == lang:
            return d
    return DIALECTS["water"]


def executable_available(cmd: str) -> bool:
    exe = cmd.split()[0]
    return shutil.which(exe) is not None


def available_toolchains() -> list[Toolchain]:
    return [t for t in TOOLCHAINS.values()
            if t.lang != "water" and executable_available(t.cmd)]
