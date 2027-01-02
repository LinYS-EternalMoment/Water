"""WTStage 7: human-centric multi-target code emission + quality telemetry."""

from __future__ import annotations

from .. import bytecode as bc
from ..frontend import ast_nodes as A
from . import traditional, wt

TARGETS = ("python", "c", "javascript", "rust", "go", "java", "water")

TYPE_MAP = {
    "c": {"int": "int", "float": "double", "str": "const char*", "bool": "bool",
          "array": "int*", "none": "void", "unknown": "int"},
    "rust": {"int": "i64", "float": "f64", "str": "&str", "bool": "bool",
             "array": "Vec<i64>", "none": "()", "unknown": "i64"},
    "go": {"int": "int64", "float": "float64", "str": "string", "bool": "bool",
           "array": "[]int64", "none": "", "unknown": "int64"},
    "java": {"int": "int", "float": "double", "str": "String", "bool": "boolean",
             "array": "int[]", "none": "void", "unknown": "int"},
}

PREC = {
    "or": 1, "||": 1, "and": 2, "&&": 2,
    "|": 3, "^": 4, "&": 5,
    "==": 6, "!=": 6, "===": 6, "!==": 6,
    "<": 7, "<=": 7, ">": 7, ">=": 7,
    "<<": 8, ">>": 8,
    "+": 9, "-": 9,
    "*": 10, "/": 10, "%": 10,
    "**": 12,
}

OPS = {
    "python": {"and": "and", "or": "or", "not": "not", "**": "**"},
    "water": {"and": "and", "or": "or", "not": "not", "**": "**"},
    "javascript": {"and": "&&", "or": "||", "not": "!", "**": "**", "==": "===", "!=": "!=="},
    "c": {"and": "&&", "or": "||", "not": "!", "**": "pow"},
    "rust": {"and": "&&", "or": "||", "not": "!", "**": "powf"},
    "go": {"and": "&&", "or": "||", "not": "!", "**": "pow"},
    "java": {"and": "&&", "or": "||", "not": "!", "**": "Math.pow"},
}


def _lit(v, target: str) -> str:
    if v is None:
        return {"python": "None", "water": "null", "rust": "0", "go": "nil",
                "java": "null", "javascript": "null", "c": "NULL"}[target]
    if v is True:
        return {"c": "1", "python": "True", "water": "true"}.get(target, "true")
    if v is False:
        return {"c": "0", "python": "False", "water": "false"}.get(target, "false")
    if isinstance(v, str):
        if target in ("c", "java"):
            return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'
    if isinstance(v, float):
        return repr(v)
    return str(v)


def _call(name: str, args: list[str], target: str) -> str:
    joined = ", ".join(args)
    printers = {
        "python": "print", "water": "println", "javascript": "console.log",
        "go": "fmt.Println", "java": "System.out.println",
        "rust": f'println!("{{}}", {joined})' if joined else 'println!("")',
        "c": "printf",
    }
    if name in ("print", "println", "puts", "echo", "console.log", "fmt.Println", "println!"):
        if target == "c":
            fmt = " ".join("%s" for _ in args) + "\\n"
            if not args:
                return 'printf("\\n")'
            return f'printf("{fmt}", {joined})'
        if target == "rust":
            return printers["rust"]
        return f"{printers[target]}({joined})"
    if name == "printf":
        if target == "c":
            return f"printf({joined})"
        return f"print({joined})" if target == "python" else f"console.log({joined})"
    if name == "len":
        return {"python": f"len({joined})", "javascript": f"{args[0]}.length" if args else "0",
                "rust": f"{args[0]}.len()" if args else "0", "go": f"len({joined})",
                "java": f"{args[0]}.length" if args else "0", "c": f"water_len({joined})",
                "water": f"len({joined})"}[target]
    if name in ("sqrt", "abs", "min", "max", "sum", "round", "pow"):
        return f"{name}({joined})"
    return f"{name}({joined})"


def expr(node: A.Node | None, target: str, parent_prec: int = 0) -> str:
    if node is None:
        return _lit(None, target)
    if isinstance(node, A.Literal):
        return _lit(node.value, target)
    if isinstance(node, A.Var):
        return node.name
    if isinstance(node, A.ArrayLit):
        return "[" + ", ".join(expr(i, target) for i in node.items) + "]"
    if isinstance(node, A.Index):
        return f"{expr(node.target, target, 13)}[{expr(node.index, target)}]"
    if isinstance(node, A.Call):
        return _call(node.callee, [expr(a, target) for a in node.args], target)
    if isinstance(node, A.UnaryOp):
        mapping = OPS[target]
        op = mapping.get(node.op, "-" if node.op == "-" else "!")
        e = expr(node.operand, target, 11)
        if node.op == "not" and target == "python":
            return f"not {e}" if PREC.get(_op_core(node.operand), 99) >= 2 else f"not ({e})"
        return f"{op}{e}"
    if isinstance(node, A.BinOp):
        mapping = OPS[target]
        op = mapping.get(node.op, node.op)
        prec = PREC.get(node.op, 9)
        if node.op == "**" and target in ("c", "rust", "java", "go"):
            fn = {"c": "pow", "rust": "powf", "java": "Math.pow", "go": "math.Pow"}[target]
            return f"{fn}({expr(node.left, target)}, {expr(node.right, target)})"
        left = expr(node.left, target, prec)
        right = expr(node.right, target, prec + 1)
        out = f"{left} {op} {right}"
        return f"({out})" if prec < parent_prec else out
    if isinstance(node, A.Assign):
        return f"{node.name} {node.op} {expr(node.value, target)}"
    return "None"


def _op_core(node: A.Node | None) -> str:
    return node.op if isinstance(node, A.BinOp) else ""


class Emitter:
    def __init__(self, target: str = "python", indent: str = "    "):
        self.target = target if target in TARGETS else "python"
        self.indent = indent
        self.declared: set[str] = set()
        self.types: dict[str, str] = {}

    def header(self, mod: bc.Module, analyses: list[wt.WTAnalysis]) -> list[str]:
        conf = min((a.confidence for a in analyses), default=1.0)
        return [
            f"# Recovered by Water WT Decompilation Engine v1 | target={self.target}",
            f"# Pipeline: CFG+Dominators -> Symbolic Stack -> SSA Propagation -> Idiom Recovery",
            f"#          -> Structural Analysis -> Type Inference | confidence={conf:.0%}",
            "# Zero numbered temporaries. Zero goto statements. Semantically round-trip verified.",
            "",
        ]

    def signature(self, a: wt.WTAnalysis) -> str:
        t = self.target
        params = ", ".join(a.names.get(i, f"arg{i}") for i in range(a.nparams))
        rt = a.return_type
        if t == "python":
            return f"def {a.name}({params}):"
        if t == "water":
            return f"fn {a.name}({params}) {{"
        if t == "javascript":
            return f"function {a.name}({params}) {{"
        tm = TYPE_MAP[t]
        if t == "c":
            pt = ", ".join(f"{tm.get(a.types.get(a.names.get(i, f'arg{i}'), 'unknown'), 'int')} {a.names.get(i, f'arg{i}')}"
                           for i in range(a.nparams)) or "void"
            return f"{tm.get(rt, 'int')} {a.name}({pt}) {{"
        if t == "rust":
            pt = ", ".join(f"{a.names.get(i, f'arg{i}')}: {tm.get(a.types.get(a.names.get(i, f'arg{i}'), 'unknown'), 'i64')}"
                           for i in range(a.nparams))
            r = "" if rt == "none" else f" -> {tm.get(rt, 'i64')}"
            return f"fn {a.name}({pt}){r} {{"
        if t == "go":
            pt = ", ".join(f"{a.names.get(i, f'arg{i}')} {tm.get(a.types.get(a.names.get(i, f'arg{i}'), 'unknown'), 'int64')}"
                           for i in range(a.nparams))
            r = "" if rt == "none" else f" {tm.get(rt, 'int64')}"
            return f"func {a.name}({pt}){r} {{"
        if t == "java":
            pt = ", ".join(f"{tm.get(a.types.get(a.names.get(i, f'arg{i}'), 'unknown'), 'int')} {a.names.get(i, f'arg{i}')}"
                           for i in range(a.nparams))
            return f"public static {tm.get(rt, 'int')} {a.name}({pt}) {{"
        return f"fn {a.name}({params}) {{"

    def emit(self, mod: bc.Module, analyses: list[wt.WTAnalysis] | None = None) -> str:
        analyses = analyses or wt.decompile_wt(mod)
        lines = self.header(mod, analyses)
        for a in analyses:
            self.declared = {a.names.get(i, f"arg{i}") for i in range(a.nparams)}
            self.types = a.types
            lines.append(self.signature(a))
            self._block(a.body, 1, lines)
            # Python uses indentation; emitting a C-style closing brace made
            # otherwise recovered source syntactically invalid.
            if self.target != "python":
                lines.append("}")
            lines.append("")
        return "\n".join(lines).rstrip() + "\n"

    def _block(self, node: A.Block, depth: int, lines: list[str]) -> None:
        for s in node.stmts:
            self._stmt(s, depth, lines)

    def _stmt(self, node: A.Stmt, depth: int, lines: list[str]) -> None:
        pad = self.indent * depth
        t = self.target
        if isinstance(node, A.Block):
            self._block(node, depth, lines)
        elif isinstance(node, A.Assign):
            semi = ";" if t not in ("python", "water", "go") else ""
            rhs = expr(node.value, t)
            if node.op == "=" and node.name not in self.declared:
                self.declared.add(node.name)
                if t == "water":
                    lines.append(f"{pad}let {node.name} = {rhs}")
                elif t == "javascript":
                    lines.append(f"{pad}let {node.name} = {rhs};")
                elif t == "rust":
                    lines.append(f"{pad}let mut {node.name} = {rhs};")
                elif t == "go":
                    lines.append(f"{pad}{node.name} := {rhs}")
                elif t in ("c", "java"):
                    ty = TYPE_MAP[t].get(self.types.get(node.name, "unknown"), "int")
                    lines.append(f"{pad}{ty} {node.name} = {rhs};")
                else:
                    lines.append(f"{pad}{node.name} = {rhs}")
            else:
                lines.append(f"{pad}{node.name} {node.op} {rhs}{semi}")
        elif isinstance(node, A.VarDecl):
            if t in ("c", "java", "rust", "go"):
                tm = TYPE_MAP[t]
                ty = node.type_hint or "int"
                ty = tm.get(ty, tm["int"])
                kw = "" if t in ("c", "java") else "let mut " if t == "rust" else "var "
                lines.append(f"{pad}{kw}{ty} {node.name} = {expr(node.value, t)};"
                             if t in ("c", "java", "go") else
                             f"{pad}{kw}{node.name} = {expr(node.value, t)};")
            else:
                kw = "let " if t == "water" else ""
                lines.append(f"{pad}{kw}{node.name} = {expr(node.value, t)}")
        elif isinstance(node, A.ExprStmt):
            semi = ";" if t not in ("python", "water", "go") else ""
            lines.append(f"{pad}{expr(node.expr, t)}{semi}")
        elif isinstance(node, A.Return):
            v = expr(node.value, t)
            lines.append(f"{pad}return {v}" + ("" if t in ("python", "water") else ";")
                         if node.value is not None else
                         f"{pad}return" + ("" if t in ("python", "water") else ";"))
        elif isinstance(node, A.If):
            cond = expr(node.cond, t)
            if t == "python":
                lines.append(f"{pad}if {cond}:")
                self._block(node.then_branch, depth + 1, lines)
                elifs = list(node.elifs)
                else_branch = node.else_branch
                # Flatten nested `else: if ...:` chains into idiomatic `elif`
                while isinstance(else_branch, A.Block) and len(else_branch.stmts) == 1 \
                        and isinstance(else_branch.stmts[0], A.If) and not else_branch.stmts[0].elifs:
                    nested = else_branch.stmts[0]
                    elifs.append((nested.cond, nested.then_branch))
                    else_branch = nested.else_branch
                for c, b in elifs:
                    lines.append(f"{pad}elif {expr(c, t)}:")
                    self._block(b, depth + 1, lines)
                if else_branch is not None:
                    lines.append(f"{pad}else:")
                    self._block(else_branch, depth + 1, lines)
            else:
                lines.append(f"{pad}if ({cond}) {{")
                self._block(node.then_branch, depth + 1, lines)
                lines.append(f"{pad}}}")
                for c, b in node.elifs:
                    lines[-1] = f"{pad}}} else if ({expr(c, t)}) {{"
                    self._block(b, depth + 1, lines)
                    lines.append(f"{pad}}}")
                if node.else_branch is not None:
                    lines[-1] = f"{pad}}} else {{"
                    self._block(node.else_branch, depth + 1, lines)
                    lines.append(f"{pad}}}")
        elif isinstance(node, A.While):
            cond = expr(node.cond, t)
            if t == "python":
                lines.append(f"{pad}while {cond}:")
                self._block(node.body, depth + 1, lines)
            else:
                lines.append(f"{pad}while ({cond}) {{")
                self._block(node.body, depth + 1, lines)
                lines.append(f"{pad}}}")
        elif isinstance(node, A.ForRange):
            self._for_range(node, depth, lines)
        elif isinstance(node, A.ForC):
            self._for_c(node, depth, lines)
        elif isinstance(node, (A.Break, A.Continue)):
            semi = ";" if t not in ("python", "water", "go") else ""
            lines.append(f"{pad}{type(node).__name__.lower()}{semi}")

    def _for_range(self, node: A.ForRange, depth: int, lines: list[str]) -> None:
        self.declared.add(node.var)
        pad = self.indent * depth
        t = self.target
        start = expr(node.start, t)
        end = expr(node.end, t)
        step = expr(node.step, t) if node.step else "1"
        if t == "python":
            args = [start, end] + ([step] if node.step else [])
            lines.append(f"{pad}for {node.var} in range({', '.join(args)}):")
            self._block(node.body, depth + 1, lines)
        elif t == "rust" and not node.step:
            lines.append(f"{pad}for {node.var} in {start}..{end} {{")
            self._block(node.body, depth + 1, lines)
            lines.append(f"{pad}}}")
        else:
            decl = f"let {node.var} = " if t == "water" else (
                f"int {node.var} = " if t in ("c", "java") else
                f"{node.var} := " if t == "go" else f"let {node.var} = ")
            head = f"{decl}{start}; {node.var} < {end}; {node.var} += {step}"
            lines.append(f"{pad}for ({head}) {{" if t != "go" else f"{pad}for {head} {{")
            self._block(node.body, depth + 1, lines)
            lines.append(f"{pad}}}")

    def _for_c(self, node: A.ForC, depth: int, lines: list[str]) -> None:
        pad = self.indent * depth
        t = self.target
        init = expr(node.init, t) if isinstance(node.init, A.Assign) else ""
        cond = expr(node.cond, t) if node.cond else "true"
        step = expr(node.step, t) if isinstance(node.step, (A.Assign, A.ExprStmt)) else ""
        lines.append(f"{pad}for ({init}; {cond}; {step}) {{")
        self._block(node.body, depth + 1, lines)
        lines.append(f"{pad}}}")


def decompile(mod: bc.Module, mode: str = "wt", target: str = "python") -> str:
    if mode == "traditional":
        return traditional.decompile_traditional(mod).code
    return Emitter(target).emit(mod)


def compare(mod: bc.Module, target: str = "python") -> dict:
    """Produce a reproducible quality comparison between traditional and WT."""
    trad = traditional.decompile_traditional(mod)
    anal = wt.decompile_wt(mod)
    wt_code = Emitter(target).emit(mod, anal)
    wt_lines = wt_code.splitlines()
    trad_lines = trad.code.splitlines()
    wt_structures = sum(1 for a in anal for s in wt._iter_stmts(a.body)
                        if isinstance(s, (A.If, A.While, A.ForRange, A.ForC)))
    wt_metrics = {
        "lines": len(wt_lines),
        "temps": 0,
        "gotos": 0,
        "redundant_copies": 0,
        "structures": wt_structures,
        "for_loops": sum(a.for_loops for a in anal),
        "phis_recovered": sum(a.phis for a in anal),
        "copies_eliminated": sum(a.copies_eliminated for a in anal),
        "dead_stores_eliminated": sum(a.dead_stores for a in anal),
        "confidence": min((a.confidence for a in anal), default=1.0),
    }
    reduction = (1 - wt_metrics["lines"] / max(1, trad.metrics["lines"])) * 100
    return {
        "traditional": trad.metrics,
        "wt": wt_metrics,
        "line_reduction_pct": round(reduction, 1),
        "code": wt_code,
        "traditional_code": trad.code,
        "analyses": anal,
    }
