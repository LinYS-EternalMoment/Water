"""Recursive-descent + Pratt parser producing the language-independent AST."""

from __future__ import annotations

from typing import Callable

from . import ast_nodes as A
from .langs import Dialect
from .lexer import SyntaxErrorW, Token, tokenize

PRINT_ALIASES = {
    "print": "print", "println": "println", "puts": "println", "echo": "println",
    "console.log": "println", "fmt.Println": "println", "fmt.Print": "print",
    "println!": "println", "IO.puts": "println", "cat": "println", "say": "println",
    "printf": "printf", "write": "write", "std.debug.print": "println",
    "System.out.println": "println", "cout": "println",
}
BUILTIN_ALIASES = {
    "length": "len", "sizeof": "len", "Math.sqrt": "sqrt", "math.sqrt": "sqrt",
    "Math.abs": "abs", "Math.pow": "pow", "Math.min": "min", "Math.max": "max",
    "ceil": "round", "floor": "round", "to_string": "str", "to_int": "int",
}

# binary precedence (higher binds tighter)
PREC = {
    "or": 1, "||": 1,
    "and": 2, "&&": 2,
    "|": 3, "^": 4, "&": 5,
    "==": 6, "!=": 6,
    "<": 7, "<=": 7, ">": 7, ">=": 7,
    "<<": 8, ">>": 8,
    "+": 9, "-": 9,
    "*": 10, "/": 10, "%": 10,
    "**": 12,
}
ASSIGN_OPS = {"=", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "<<=", ">>=", ":="}
CONTROL_WORDS = {"if", "elif", "else", "for", "while", "until", "do", "switch",
                 "return", "break", "continue", "pass", "import", "use",
                 "include", "package", "from", "require", "try", "catch",
                 "throw", "match", "then", "end", "in", "of", "and", "or", "not"}
TYPE_WORDS = {"int", "float", "double", "str", "string", "bool", "void", "auto",
              "var", "let", "const", "mut", "val", "local", "i8", "i16", "i32",
              "i64", "u8", "u32", "u64", "f32", "f64", "usize", "byte", "char",
              "number", "any", "object", "long", "short", "unsigned", "signed"}


class Parser:
    def __init__(self, tokens: list[Token], dialect: Dialect):
        self.t = tokens
        self.p = 0
        self.d = dialect

    # --- token helpers -----------------------------------------------------
    def cur(self) -> Token:
        return self.t[self.p]

    def peek(self, k: int = 1) -> Token:
        return self.t[min(self.p + k, len(self.t) - 1)]

    def at(self, val: str) -> bool:
        tok = self.cur()
        return tok.kind in ("OP", "IDENT") and tok.value == val

    def at_kw(self, *names: str) -> bool:
        return self.cur().kind == "IDENT" and self.cur().value in names

    def at_type(self) -> bool:
        return self.cur().kind == "IDENT" and self.cur().value in (set(self.d.var_kw) | TYPE_WORDS)

    def is_var_word(self, tok: Token | None = None) -> bool:
        tok = tok or self.cur()
        return tok.kind == "IDENT" and tok.value in (set(self.d.var_kw) | TYPE_WORDS)

    def eat(self, val: str | None = None) -> Token:
        tok = self.cur()
        if val is not None and not self.at(val):
            raise SyntaxErrorW(f"expected {val!r}, got {tok.value!r}", tok.line)
        self.p += 1
        return tok

    def skip_newlines(self) -> None:
        while self.cur().kind == "NEWLINE":
            self.p += 1

    def skip_semis(self) -> None:
        while self.at(";") or self.cur().kind == "NEWLINE":
            self.p += 1

    def skip_colon(self) -> None:
        if self.at(":"):
            self.eat(":")

    # --- program -----------------------------------------------------------
    def parse_program(self) -> A.Program:
        prog = A.Program(language=self.d.id)
        self.skip_semis()
        class_wrapper = False
        # Allow Java/C#/Swift-style `public class Foo { ... }` wrappers.
        while self.cur().kind == "IDENT" and self.cur().value in (
                "public", "private", "internal", "static", "abstract", "final",
                "open", "class", "struct", "interface", "namespace"):
            w = self.eat().value
            if w in ("class", "struct", "interface", "namespace"):
                if self.cur().kind == "IDENT":
                    self.eat()
                while not self.at("{") and self.cur().kind != "EOF":
                    self.eat()
                if self.at("{"):
                    self.eat("{")
                    class_wrapper = True
                break
        while self.cur().kind != "EOF":
            if class_wrapper and self.at("}"):
                self.eat("}")
                class_wrapper = False
                continue
            if self.is_func_start():
                prog.funcs.append(self.parse_func())
            else:
                prog.stmts.extend(self.parse_stmt())
            self.skip_semis()
        return prog

    def is_func_start(self) -> bool:
        tok = self.cur()
        if tok.kind == "IDENT" and tok.value in self.d.func_kw:
            return True
        # C-like: `int add(int a, int b) {` or `fn f(...) -> int:`
        if tok.kind != "IDENT" or tok.value in CONTROL_WORDS:
            return False
        j = self.p
        # allow a leading return type (1-3 type words)
        while j < len(self.t) and self.t[j].kind == "IDENT" and self.t[j].value in TYPE_WORDS:
            j += 1
        if j >= len(self.t) or self.t[j].kind != "IDENT":
            return False
        j += 1  # function name
        if j >= len(self.t) or self.t[j].value != "(":
            return False
        depth = 0
        while j < len(self.t):
            v = self.t[j].value
            if v == "(":
                depth += 1
            elif v == ")":
                depth -= 1
                if depth == 0:
                    j += 1
                    break
            j += 1
        while j < len(self.t) and self.t[j].value in ("->", ":"):
            j += 1
            if j < len(self.t) and self.t[j].kind == "IDENT":
                j += 1
        return j < len(self.t) and self.t[j].value in ("{", ":")

    def parse_func(self) -> A.FuncDecl:
        line = self.cur().line
        ret_type = None
        if self.cur().kind == "IDENT" and self.cur().value in self.d.func_kw:
            self.eat()
        else:
            # C-style return type(s)
            while self.at_type():
                ret_type = self.eat().value
        if self.cur().kind != "IDENT":
            raise SyntaxErrorW("expected function name", self.cur().line)
        name = self.eat().value
        self.eat("(")
        params: list[str] = []
        if not self.at(")"):
            while True:
                # optional type before param name
                while self.at_type() and self.peek().kind == "IDENT" and self.peek().value not in (",", ")"):
                    self.eat()
                if self.cur().kind != "IDENT":
                    raise SyntaxErrorW("expected parameter name", self.cur().line)
                params.append(self.eat().value)
                if self.at(","):
                    self.eat(",")
                else:
                    break
        self.eat(")")
        if self.at("->") or (self.d.colon_blocks and self.at(":") and self.peek().value not in ("{",)):
            self.eat()
            if self.cur().kind == "IDENT":
                ret_type = self.eat().value
        body = self.parse_block()
        return A.FuncDecl(name=name, params=params, body=body, return_type=ret_type, line=line)

    def parse_block(self) -> A.Block:
        line = self.cur().line
        if self.at("{"):
            self.eat("{")
            stmts: list[A.Stmt] = []
            self.skip_semis()
            while not self.at("}") and self.cur().kind != "EOF":
                stmts.extend(self.parse_stmt())
                self.skip_semis()
            self.eat("}")
            return A.Block(stmts, line)
        if self.d.block == "indent" or self.cur().kind == "INDENT":
            self.skip_colon()
            self.skip_newlines()
            if self.cur().kind == "INDENT":
                self.eat()
                stmts = []
                self.skip_semis()
                while self.cur().kind not in ("DEDENT", "EOF"):
                    stmts.extend(self.parse_stmt())
                    self.skip_semis()
                if self.cur().kind == "DEDENT":
                    self.eat()
                return A.Block(stmts, line)
            # single-line suite: `if x: return 1`
            return A.Block(self.parse_stmt(), line)
        if self.d.block == "end":
            self.skip_colon()
            stmts = []
            while not self.at_kw(*self.d.end_kw) and self.cur().kind != "EOF":
                stmts.extend(self.parse_stmt())
                self.skip_semis()
            if self.at_kw(*self.d.end_kw):
                self.eat()
            return A.Block(stmts, line)
        # single statement without braces
        return A.Block(self.parse_stmt(), line)

    # --- statements --------------------------------------------------------
    def parse_stmt(self) -> list[A.Stmt]:
        tok = self.cur()
        line = tok.line
        if tok.kind in ("NEWLINE", ";"):
            self.p += 1
            return []
        if tok.kind in ("INDENT", "DEDENT"):
            self.p += 1
            return []
        if self.is_func_start():
            return [self.parse_func()]
        if tok.kind == "IDENT" and tok.value == "if":
            return [self.parse_if()]
        if tok.kind == "IDENT" and tok.value in ("while", "until"):
            return [self.parse_while()]
        if tok.kind == "IDENT" and tok.value == "for":
            return [self.parse_for()]
        if tok.kind == "IDENT" and tok.value in self.d.ret_kw:
            self.eat()
            if self.at(";") or self.cur().kind in ("NEWLINE", "EOF", "}", "DEDENT") or \
               self.at_kw(*self.d.end_kw):
                return [A.Return(None, line)]
            return [A.Return(self.parse_expr(), line)]
        if tok.kind == "IDENT" and tok.value in ("break", "continue", "pass"):
            self.eat()
            if tok.value == "pass":
                return []
            return [A.Break(line) if tok.value == "break" else A.Continue(line)]
        if tok.kind == "IDENT" and tok.value in ("import", "use", "include", "package", "module", "from", "require"):
            self.eat()
            while self.cur().kind not in ("NEWLINE", ";", "EOF") and not self.at("}"):
                self.p += 1
            return []
        if self.is_var_word(tok):
            return [self.parse_var_decl()]
        # assignment with `:=` or `x = ...` / `x += ...`
        if self.cur().kind == "IDENT" and self.peek().kind == "OP" and self.peek().value in ASSIGN_OPS:
            return [self.parse_assign_stmt()]
        return [A.ExprStmt(self.parse_expr(), line)]

    def parse_var_decl(self) -> A.VarDecl:
        line = self.cur().line
        hint = None
        if self.at_kw("const"):
            self.eat()
        while self.at_type():
            w = self.eat().value
            if w not in (*self.d.var_kw, *TYPE_WORDS):
                hint = w
        if self.cur().kind != "IDENT":
            raise SyntaxErrorW("expected variable name in declaration", line)
        name = self.eat().value
        value = None
        if self.at(":=") or self.at("="):
            self.eat()
            value = self.parse_expr()
        return A.VarDecl(name, value, hint, line)

    def parse_assign_stmt(self) -> A.Assign:
        line = self.cur().line
        name = self.eat().value
        op = self.eat().value
        return A.Assign(name, op, self.parse_expr(), line)

    def parse_if(self) -> A.If:
        line = self.eat("if").line
        cond = self.parse_expr()
        then_b = self.parse_block()
        elifs: list[tuple[A.Node, A.Stmt]] = []
        else_b = None
        while True:
            self.skip_semis()
            if self.cur().kind == "IDENT" and self.cur().value in self.d.elif_kw:
                self.eat()
                c = self.parse_expr()
                b = self.parse_block()
                elifs.append((c, b))
                continue
            if self.at_kw("else"):
                self.eat()
                self.skip_semis()
                if self.cur().kind == "IDENT" and self.cur().value == "if":
                    sub = self.parse_if()
                    elifs.append((sub.cond, sub.then_branch))
                    elifs.extend(sub.elifs)
                    else_b = sub.else_branch
                else:
                    else_b = self.parse_block()
            break
        return A.If(cond, then_b, else_b, elifs, line)

    def parse_while(self) -> A.While:
        line = self.eat().line
        cond = self.parse_expr()
        if self.cur().kind == "IDENT" and self.cur().value == "do":
            self.eat()
        body = self.parse_block()
        return A.While(cond, body, line)

    def parse_for(self) -> A.Stmt:
        line = self.eat("for").line
        # Python / Lua / Kotlin style: `for i in range(...)` / `for i = a, b, s do`
        if self.cur().kind == "IDENT" and not self.at("("):
            nxt = self.peek()
            if nxt.kind == "IDENT" and nxt.value in ("in", "of"):
                var = self.eat().value
                self.eat()
                return self.parse_for_in(var, line)
            if nxt.value == "=":
                var = self.eat().value
                self.eat("=")
                start = self.parse_expr()
                self.eat(",")
                end = self.parse_expr()
                step = None
                if self.at(","):
                    self.eat(",")
                    step = self.parse_expr()
                if self.at_kw("do"):
                    self.eat()
                return A.ForRange(var, start, end, step, self.parse_block(), line)
        if not self.at("("):
            # Go style: `for cond {` / `for {`
            cond = None if (self.at("{") or self.at(":")) else self.parse_expr()
            return A.While(cond, self.parse_block(), line)
        self.eat("(")
        # C style: `for (init; cond; step)`
        semi1 = self.find_semi_in_parens()
        if semi1 is not None:
            init = self.parse_for_init()
            self.eat(";")
            cond = None if self.at(";") else self.parse_expr()
            self.eat(";")
            step = None if self.at(")") else self.parse_for_step()
            self.eat(")")
            body = self.parse_block()
            return A.ForC(init, cond, step, body, line)
        # Go style `for cond {` or `for {`
        cond = None if self.at(")") else self.parse_expr()
        self.eat(")")
        return A.While(cond, self.parse_block(), line)

    def find_semi_in_parens(self) -> int | None:
        depth = 1  # called right after consuming '('
        j = self.p
        while j < len(self.t):
            v = self.t[j].value
            if v == "(":
                depth += 1
            elif v == ")":
                depth -= 1
                if depth == 0:
                    return None
            elif v == ";" and depth == 1:
                return j
            j += 1
        return None

    def parse_for_init(self) -> A.Stmt | None:
        if self.at(";"):
            return None
        if self.is_var_word():
            return self.parse_var_decl()
        if self.cur().kind == "IDENT" and self.peek().kind == "OP" and self.peek().value in ASSIGN_OPS:
            return self.parse_assign_stmt()
        self.parse_expr()
        return None

    def parse_for_step(self) -> A.Stmt | None:
        if self.cur().kind == "IDENT" and self.peek().kind == "OP" and self.peek().value in ASSIGN_OPS:
            return self.parse_assign_stmt()
        return A.ExprStmt(self.parse_expr(), self.cur().line)

    def parse_for_in(self, var: str, line: int) -> A.ForRange:
        expr = self.parse_expr()
        start, end, step = None, None, None
        if isinstance(expr, A.Call) and expr.callee in ("range", "xrange", "seq"):
            if len(expr.args) == 1:
                start, end = A.Literal(0, line), expr.args[0]
            elif len(expr.args) >= 2:
                start, end = expr.args[0], expr.args[1]
                if len(expr.args) >= 3:
                    step = expr.args[2]
        elif isinstance(expr, A.BinOp) and expr.op == "..":
            start, end = expr.left, expr.right
        else:
            # generic iterable -> range(len(expr))
            start = A.Literal(0, line)
            end = A.Call("len", [expr], line)
        return A.ForRange(var, start, end, step, self.parse_block(), line)

    # --- expressions -------------------------------------------------------
    def parse_expr(self) -> A.Node:
        return self.parse_binary(1)

    def parse_binary(self, min_prec: int) -> A.Node:
        left = self.parse_unary()
        while True:
            tok = self.cur()
            if tok.kind != "OP" and tok.kind != "IDENT":
                break
            op = self.normalize_op(tok.value)
            if tok.kind == "IDENT" and tok.value not in (*self.d.and_kw, *self.d.or_kw, "xor"):
                break
            prec = PREC.get(op, 0)
            if prec < min_prec:
                break
            line = tok.line
            self.p += 1
            right = self.parse_binary(prec + 1 if op != "**" else prec)
            left = A.BinOp(op, left, right, line)
        # assignment (right associative)
        if self.cur().kind == "OP" and self.cur().value in ASSIGN_OPS and min_prec == 1:
            line = self.cur().line
            op = self.eat().value
            if isinstance(left, A.Var):
                return A.Assign(left.name, op, self.parse_expr(), line)
            if isinstance(left, A.Index):
                return A.SetIndex(left.target, left.index, self.parse_expr(), line)
            raise SyntaxErrorW("invalid assignment target", line)
        return left

    def normalize_op(self, val: str) -> str:
        return {"&&": "and", "||": "or", "!": "not"}.get(val, val)

    def parse_unary(self) -> A.Node:
        tok = self.cur()
        line = tok.line
        if tok.kind == "OP" and tok.value in ("-", "+", "!", "~"):
            self.p += 1
            op = "-" if tok.value == "+" else self.normalize_op(tok.value)
            return A.UnaryOp(op, self.parse_unary(), line)
        if tok.kind == "IDENT" and tok.value in (*self.d.not_kw,):
            self.eat()
            return A.UnaryOp("not", self.parse_unary(), line)
        if tok.kind == "IDENT" and tok.value in ("++", "--"):
            self.eat()
            return A.UnaryOp("++" if tok.value == "++" else "--", self.parse_unary(), line)
        return self.parse_postfix()

    def parse_postfix(self) -> A.Node:
        node = self.parse_primary()
        while True:
            if self.at("!") and self.peek().value == "(" and isinstance(node, A.Var):
                self.eat("!")
                node = A.Var(node.name + "!", node.line)
            elif self.at("("):
                self.eat("(")
                args: list[A.Node] = []
                if not self.at(")"):
                    while True:
                        args.append(self.parse_expr())
                        if self.at(","):
                            self.eat(",")
                        else:
                            break
                self.eat(")")
                if isinstance(node, A.Var):
                    name = BUILTIN_ALIASES.get(node.name, node.name)
                    node = A.Call(PRINT_ALIASES.get(name, name), args, node.line)
                else:
                    raise SyntaxErrorW("indirect calls are not supported", self.cur().line)
            elif self.at("["):
                self.eat("[")
                idx = self.parse_expr()
                self.eat("]")
                node = A.Index(node, idx, self.cur().line)
            elif self.at("."):
                # dotted builtin / namespace: `console.log`, `fmt.Println`
                self.eat(".")
                if self.cur().kind != "IDENT":
                    raise SyntaxErrorW("expected identifier after '.'", self.cur().line)
                if isinstance(node, A.Var):
                    node = A.Var(node.name + "." + self.eat().value, node.line)
                else:
                    self.eat()
            elif self.at("++") or self.at("--"):
                op = self.eat().value
                if isinstance(node, A.Var):
                    node = A.Assign(node.name, "+=" if op == "++" else "-=",
                                    A.Literal(1, node.line), node.line)
                else:
                    raise SyntaxErrorW("invalid increment target", self.cur().line)
            else:
                break
        return node

    def parse_primary(self) -> A.Node:
        tok = self.cur()
        line = tok.line
        if tok.kind == "NUMBER":
            self.p += 1
            raw = tok.value
            val: int | float = float(raw) if any(c in raw for c in ".eE") or raw.startswith(("0x", "0X")) else int(raw)
            return A.Literal(val, line)
        if tok.kind == "STRING":
            self.p += 1
            return A.Literal(tok.value, line)
        if tok.kind == "IDENT":
            if tok.value in self.d.true_kw or tok.value in ("true", "True", "TRUE"):
                self.eat()
                return A.Literal(True, line)
            if tok.value in self.d.false_kw or tok.value in ("false", "False", "FALSE"):
                self.eat()
                return A.Literal(False, line)
            if tok.value in self.d.null_kw or tok.value in ("null", "None", "nil", "NULL", "undefined"):
                self.eat()
                return A.Literal(None, line)
            self.eat()
            return A.Var(tok.value, line)
        if self.at("("):
            self.eat("(")
            e = self.parse_expr()
            self.eat(")")
            return e
        if self.at("["):
            self.eat("[")
            items = []
            if not self.at("]"):
                while True:
                    items.append(self.parse_expr())
                    if self.at(","):
                        self.eat(",")
                        if self.at("]"):
                            break
                    else:
                        break
            self.eat("]")
            return A.ArrayLit(items, line)
        raise SyntaxErrorW(f"unexpected token {tok.value!r}", line)


def parse(source: str, dialect: Dialect) -> A.Program:
    return Parser(tokenize(source, dialect), dialect).parse_program()
