"""Language-independent AST shared by all Water frontends and by WT emission.

Every node carries a source `line` as its **last** field so positional
construction is unambiguous for all dialects.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Node:
    pass


# --- expressions -----------------------------------------------------------

@dataclass
class Literal(Node):
    value: Any = None
    line: int = 0


@dataclass
class Var(Node):
    name: str = ""
    line: int = 0


@dataclass
class BinOp(Node):
    op: str = "+"
    left: Node | None = None
    right: Node | None = None
    line: int = 0


@dataclass
class UnaryOp(Node):
    op: str = "-"
    operand: Node | None = None
    line: int = 0


@dataclass
class Call(Node):
    callee: str = ""
    args: list[Node] = field(default_factory=list)
    line: int = 0


@dataclass
class Index(Node):
    target: Node | None = None
    index: Node | None = None
    line: int = 0


@dataclass
class ArrayLit(Node):
    items: list[Node] = field(default_factory=list)
    line: int = 0


@dataclass
class Assign(Node):
    name: str = ""
    op: str = "="           # =, +=, -=, *=, ...
    value: Node | None = None
    line: int = 0


@dataclass
class SetIndex(Node):
    target: Node | None = None
    index: Node | None = None
    value: Node | None = None
    line: int = 0


# --- statements ------------------------------------------------------------

@dataclass
class Stmt(Node):
    pass


@dataclass
class ExprStmt(Stmt):
    expr: Node | None = None
    line: int = 0


@dataclass
class VarDecl(Stmt):
    name: str = ""
    value: Node | None = None
    type_hint: str | None = None
    line: int = 0


@dataclass
class Block(Stmt):
    stmts: list[Stmt] = field(default_factory=list)
    line: int = 0


@dataclass
class If(Stmt):
    cond: Node | None = None
    then_branch: Stmt | None = None
    else_branch: Stmt | None = None
    elifs: list[tuple[Node, Stmt]] = field(default_factory=list)
    line: int = 0


@dataclass
class While(Stmt):
    cond: Node | None = None
    body: Stmt | None = None
    line: int = 0


@dataclass
class ForC(Stmt):
    init: Stmt | None = None
    cond: Node | None = None
    step: Stmt | None = None
    body: Stmt | None = None
    line: int = 0


@dataclass
class ForRange(Stmt):
    var: str = ""
    start: Node | None = None
    end: Node | None = None
    step: Node | None = None
    body: Stmt | None = None
    line: int = 0


@dataclass
class Return(Stmt):
    value: Node | None = None
    line: int = 0


@dataclass
class Break(Stmt):
    line: int = 0


@dataclass
class Continue(Stmt):
    line: int = 0


@dataclass
class FuncDecl(Stmt):
    name: str = ""
    params: list[str] = field(default_factory=list)
    body: Block = field(default_factory=Block)
    return_type: str | None = None
    line: int = 0


@dataclass
class Program:
    funcs: list[FuncDecl] = field(default_factory=list)
    stmts: list[Stmt] = field(default_factory=list)
    language: str = "water"
