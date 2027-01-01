"""Water compiler: dialect AST -> WIR stack code -> WBC module."""

from __future__ import annotations

from . import ast_nodes as A
from .langs import Dialect, dialect_for
from .lexer import SyntaxErrorW
from .parser import parse
from .. import bytecode as bc

BIN_CODE = {
    "+": bc.ADD, "-": bc.SUB, "*": bc.MUL, "/": bc.DIV, "//": bc.DIV,
    "%": bc.MOD, "**": bc.POW, "^": bc.BIT_XOR,
    "==": bc.EQ, "!=": bc.NE, "<": bc.LT, "<=": bc.LE, ">": bc.GT, ">=": bc.GE,
    "and": bc.AND, "&&": bc.AND, "or": bc.OR, "||": bc.OR,
    "&": bc.BIT_AND, "|": bc.BIT_OR, "<<": bc.SHL, ">>": bc.SHR,
}
AUG_TO_BIN = {
    "+=": bc.ADD, "-=": bc.SUB, "*=": bc.MUL, "/=": bc.DIV, "%=": bc.MOD,
    "&=": bc.BIT_AND, "|=": bc.BIT_OR, "^=": bc.BIT_XOR,
    "<<=": bc.SHL, ">>=": bc.SHR,
}


class FuncCompiler:
    def __init__(self, mod: bc.Module, fn: bc.Function):
        self.mod = mod
        self.fn = fn
        self.slots: dict[str, int] = {}
        for i, name in enumerate(fn.local_names[:fn.nparams]):
            self.slots[name] = i
        self.loops: list[tuple[list[int], list[int]]] = []

    def emit(self, op: int, arg: int = 0, arg2: int = 0) -> int:
        idx = len(self.fn.code)
        self.fn.code.append(bc.Instr(op, arg, arg2, idx))
        return idx

    def slot(self, name: str) -> int:
        if name not in self.slots:
            idx = len(self.fn.local_names)
            self.fn.local_names.append(name)
            self.slots[name] = idx
            self.fn.nlocals = max(self.fn.nlocals, idx + 1)
        return self.slots[name]

    def temp(self) -> int:
        idx = len(self.fn.local_names)
        self.fn.local_names.append("")
        self.fn.nlocals = max(self.fn.nlocals, idx + 1)
        return idx

    def patch(self, ip: int, target: int | None = None) -> None:
        self.fn.code[ip].arg = len(self.fn.code) if target is None else target

    # --- expressions -------------------------------------------------------
    def expr(self, node: A.Node | None) -> None:
        if node is None:
            self.emit(bc.PUSH_NULL)
            return
        if isinstance(node, A.Literal):
            v = node.value
            if v is True:
                self.emit(bc.PUSH_TRUE)
            elif v is False:
                self.emit(bc.PUSH_FALSE)
            elif v is None:
                self.emit(bc.PUSH_NULL)
            else:
                self.emit(bc.PUSH_CONST, self.mod.const_index(v))
        elif isinstance(node, A.Var):
            if node.name in self.slots:
                self.emit(bc.LOAD_LOCAL, self.slots[node.name])
            else:
                self.emit(bc.LOAD_GLOBAL, self.mod.const_str_index(node.name))
        elif isinstance(node, A.ArrayLit):
            for item in node.items:
                self.expr(item)
            self.emit(bc.MAKE_ARRAY, len(node.items))
        elif isinstance(node, A.Index):
            self.expr(node.target)
            self.expr(node.index)
            self.emit(bc.INDEX_GET)
        elif isinstance(node, A.Call):
            for arg in node.args:
                self.expr(arg)
            self.emit(bc.CALL, self.mod.const_str_index(node.callee), len(node.args))
        elif isinstance(node, A.UnaryOp):
            if node.op in ("++", "--"):
                if not isinstance(node.operand, A.Var):
                    raise SyntaxErrorW("invalid increment target", node.line)
                self.assign(A.Assign(node.operand.name, "+=" if node.op == "++" else "-=",
                                     A.Literal(1, node.line), node.line))
            else:
                self.expr(node.operand)
                self.emit(bc.NEG if node.op == "-" else bc.NOT)
        elif isinstance(node, A.BinOp):
            if node.op in ("and", "or", "&&", "||"):
                self.expr(node.left)
                # *_KEEP jumps consume the tested value on fallthrough and
                # preserve it on the taken edge; no extra POP is needed.
                jump = self.emit(bc.JMP_IF_FALSE_KEEP if node.op in ("and", "&&")
                                 else bc.JMP_IF_TRUE_KEEP, 0)
                self.expr(node.right)
                self.patch(jump)
            else:
                self.expr(node.left)
                self.expr(node.right)
                op = BIN_CODE.get(node.op)
                if op is None:
                    raise SyntaxErrorW(f"unsupported operator {node.op!r}", node.line)
                self.emit(op)
        elif isinstance(node, A.Assign):
            self.assign(node)
        elif isinstance(node, A.SetIndex):
            self.expr(node.target)
            self.expr(node.index)
            self.expr(node.value)
            self.emit(bc.INDEX_SET)
        else:
            raise SyntaxErrorW(f"cannot compile expression {type(node).__name__}", getattr(node, "line", 0))

    def assign(self, node: A.Assign) -> None:
        slot = self.slot(node.name)
        if node.op in AUG_TO_BIN:
            self.expr(node.value)
            self.emit(bc.AUG_LOCAL, slot, AUG_TO_BIN[node.op])
        elif node.op in ("=", ":="):
            self.expr(node.value)
            self.emit(bc.STORE_LOCAL, slot)
        else:
            raise SyntaxErrorW(f"unsupported assignment operator {node.op!r}", node.line)

    # --- statements --------------------------------------------------------
    def stmts(self, nodes: list[A.Stmt]) -> None:
        for s in nodes:
            self.stmt(s)

    def stmt(self, node: A.Stmt) -> None:
        if isinstance(node, A.Block):
            self.stmts(node.stmts)
        elif isinstance(node, A.VarDecl):
            slot = self.slot(node.name)
            self.expr(node.value)
            self.emit(bc.STORE_LOCAL, slot)
        elif isinstance(node, A.Assign):
            self.assign(node)
        elif isinstance(node, A.ExprStmt):
            if isinstance(node.expr, A.Assign):
                self.assign(node.expr)   # i++/i-- produce no stack value
            else:
                self.expr(node.expr)
                self.emit(bc.POP)
        elif isinstance(node, A.Return):
            self.expr(node.value)
            self.emit(bc.RET)
        elif isinstance(node, A.If):
            self.stmt_if(node)
        elif isinstance(node, A.While):
            self.stmt_while(node.cond, node.body)
        elif isinstance(node, A.ForC):
            if node.init:
                self.stmt(node.init)
            self.stmt_while(node.cond, node.body, post=node.step)
        elif isinstance(node, A.ForRange):
            self.stmt_for_range(node)
        elif isinstance(node, A.Break):
            if not self.loops:
                raise SyntaxErrorW("break outside loop", node.line)
            self.loops[-1][1].append(self.emit(bc.JMP, 0))
        elif isinstance(node, A.Continue):
            if not self.loops:
                raise SyntaxErrorW("continue outside loop", node.line)
            self.loops[-1][0].append(self.emit(bc.JMP, 0))
        elif isinstance(node, A.FuncDecl):
            raise SyntaxErrorW("nested functions are not supported", node.line)
        else:
            raise SyntaxErrorW(f"cannot compile statement {type(node).__name__}", node.line)

    def stmt_if(self, node: A.If) -> None:
        branches = [(node.cond, node.then_branch)] + list(node.elifs)
        exits: list[int] = []
        for cond, body in branches:
            self.expr(cond)
            j = self.emit(bc.JMP_IF_FALSE, 0)
            self.stmt(body)
            exits.append(self.emit(bc.JMP, 0))
            self.patch(j)
        if node.else_branch is not None:
            self.stmt(node.else_branch)
        for e in exits:
            self.patch(e)

    def stmt_while(self, cond: A.Node | None, body: A.Stmt | None,
                   post: A.Stmt | None = None) -> None:
        head = len(self.fn.code)
        self.expr(cond)
        exit_j = self.emit(bc.JMP_IF_FALSE, 0)
        cont_patches: list[int] = []
        break_patches: list[int] = []
        self.loops.append((cont_patches, break_patches))
        self.stmt(body)
        cont_target = len(self.fn.code)
        if post is not None:
            self.stmt(post)
        self.emit(bc.JMP, head)
        self.patch(exit_j)
        self.loops.pop()
        for p in cont_patches:
            self.patch(p, cont_target)
        for p in break_patches:
            self.patch(p)

    def stmt_for_range(self, node: A.ForRange) -> None:
        slot = self.slot(node.var)
        end_tmp = self.temp()
        step_tmp = self.temp() if node.step is not None else None
        self.expr(node.start)
        self.emit(bc.STORE_LOCAL, slot)
        self.expr(node.end)
        self.emit(bc.STORE_LOCAL, end_tmp)
        if step_tmp is not None:
            self.expr(node.step)
            self.emit(bc.STORE_LOCAL, step_tmp)
        head = len(self.fn.code)
        self.emit(bc.LOAD_LOCAL, slot)
        self.emit(bc.LOAD_LOCAL, end_tmp)
        self.emit(bc.LT)
        exit_j = self.emit(bc.JMP_IF_FALSE, 0)
        cont_patches: list[int] = []
        break_patches: list[int] = []
        self.loops.append((cont_patches, break_patches))
        self.stmt(node.body)
        cont_target = len(self.fn.code)
        if step_tmp is not None:
            self.emit(bc.LOAD_LOCAL, step_tmp)
            self.emit(bc.AUG_LOCAL, slot, bc.ADD)
        else:
            self.emit(bc.INCR_LOCAL, slot)
        self.emit(bc.JMP, head)
        self.patch(exit_j)
        self.loops.pop()
        for p in cont_patches:
            self.patch(p, cont_target)
        for p in break_patches:
            self.patch(p)


def AUG_OP_IDX(binop: int) -> int:
    return bc.AUG_OP_TABLE.index(binop)


def compile_source(source: str, language: str = "water", strip_symbols: bool = False,
                   meta: dict[str, str] | None = None) -> bc.Module:
    """Compile source text in `language` to a Water Bytecode module."""
    dialect: Dialect = dialect_for(language)
    prog = parse(source, dialect)
    mod = bc.Module()
    mod.meta = dict(meta or {})
    mod.meta.setdefault("source_lang", dialect.name)
    mod.meta.setdefault("compiler", "Water 1.0")

    for fd in prog.funcs:
        fn = bc.Function(fd.name, len(fd.params), len(fd.params), local_names=list(fd.params))
        compiler = FuncCompiler(mod, fn)
        compiler.stmt(fd.body)
        compiler.emit(bc.PUSH_NULL)
        compiler.emit(bc.RET)
        _resolve_offsets(fn)
        mod.functions.append(fn)

    if prog.stmts or not mod.functions:
        fn = bc.Function("main", 0, 0, local_names=[])
        compiler = FuncCompiler(mod, fn)
        compiler.stmts(prog.stmts)
        compiler.emit(bc.PUSH_NULL)
        compiler.emit(bc.RET)
        _resolve_offsets(fn)
        mod.functions.append(fn)

    mod.has_symbols = not strip_symbols
    if strip_symbols:
        for fn in mod.functions:
            fn.local_names = [""] * fn.nlocals
    return mod


def compile_file(path: str, language: str | None = None, strip_symbols: bool = False) -> bc.Module:
    from pathlib import Path
    p = Path(path)
    src = p.read_text(encoding="utf-8")
    if language is None:
        from .langs import infer_language
        language = infer_language(p)
    return compile_source(src, language, strip_symbols=strip_symbols, meta={"source_file": p.name})


def _resolve_offsets(fn: bc.Function) -> None:
    off = 0
    for ins in fn.code:
        ins.offset = off
        off += bc.OP_SIZE[ins.op]
