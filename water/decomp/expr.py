"""WT expression IR: symbolic stack values, SSA-like nodes and simplifier.

Unlike the traditional decompiler (which spills every stack slot to `vN`), WT
evaluates the operand stack *symbolically*, producing expression trees. A
ollection of algebraic identities, constant folding and phi reduction then
removes the compiler's mechanical scaffolding.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .. import bytecode as bc
from ..vm import _binop


class E:
    pass


@dataclass
class Const(E):
    value: Any = None


@dataclass
class Slot(E):
    index: int = 0


@dataclass
class Global(E):
    name: str = ""


@dataclass
class Snapshot(E):
    """Immutable SSA value: contents of variable `name` at its definition point."""
    name: str = ""
    slot: int | None = None


@dataclass
class Bin(E):
    op: str = "+"
    left: E | None = None
    right: E | None = None


@dataclass
class Un(E):
    op: str = "-"
    operand: E | None = None


@dataclass
class Call(E):
    name: str = ""
    args: list[E] = field(default_factory=list)


@dataclass
class Index(E):
    target: E | None = None
    index: E | None = None


@dataclass
class Array(E):
    items: list[E] = field(default_factory=list)


@dataclass
class Phi(E):
    # [(incoming_block_id, value)]; `slot` marks an SSA phi for a mutable local
    options: list[tuple[int, E]] = field(default_factory=list)
    slot: int | None = None


def const_of(e: E | None) -> tuple[bool, Any]:
    return (True, e.value) if isinstance(e, Const) else (False, None)


def is_slot(e: E | None, index: int | None = None) -> bool:
    return isinstance(e, Slot) and (index is None or e.index == index)


def simplify(e: E | None, depth: int = 0) -> E:
    """Recursively fold constants, apply algebraic identities and reduce phis."""
    if e is None or depth > 24:
        return e if e is not None else Const(None)
    if isinstance(e, (Const, Slot, Global, Snapshot)):
        return e
    if isinstance(e, Bin):
        left, right = simplify(e.left, depth + 1), simplify(e.right, depth + 1)
        l_ok, lv = const_of(left)
        r_ok, rv = const_of(right)
        if l_ok and r_ok and e.op in bc.BINOPS.values():
            try:
                opcode = next(k for k, v in bc.BINOPS.items() if v == e.op)
                return Const(_binop(opcode, lv, rv))
            except Exception:
                pass
        op = e.op
        if op == "+":
            if l_ok and lv == 0:
                return right
            if r_ok and rv == 0:
                return left
        elif op == "-":
            if r_ok and rv == 0:
                return left
            if left == right:
                return Const(0)
        elif op == "*":
            if (l_ok and lv == 0) or (r_ok and rv == 0):
                return Const(0)
            if l_ok and lv == 1:
                return right
            if r_ok and rv == 1:
                return left
        elif op == "/":
            if r_ok and rv == 1:
                return left
        elif op == "%":
            if r_ok and rv == 1:
                return Const(0)
        elif op == "**":
            if r_ok and rv == 1:
                return left
            if r_ok and rv == 0:
                return Const(1)
        elif op == "and":
            if l_ok:
                return right if lv else Const(False)
            if r_ok:
                return left if rv else Const(False)
        elif op == "or":
            if l_ok:
                return Const(True) if lv else right
            if r_ok:
                return Const(True) if rv else left
        return Bin(op, left, right)
    if isinstance(e, Un):
        operand = simplify(e.operand, depth + 1)
        ok, v = const_of(operand)
        if ok:
            if e.op == "-":
                return Const(-v)
            if e.op == "not":
                return Const(not v)
        if e.op == "-" and isinstance(operand, Un) and operand.op == "-":
            return operand.operand
        if e.op == "not" and isinstance(operand, Un) and operand.op == "not":
            return operand.operand
        return Un(e.op, operand)
    if isinstance(e, Call):
        return Call(e.name, [simplify(a, depth + 1) for a in e.args])
    if isinstance(e, Index):
        return Index(simplify(e.target, depth + 1), simplify(e.index, depth + 1))
    if isinstance(e, Array):
        return Array([simplify(i, depth + 1) for i in e.items])
    if isinstance(e, Phi):
        opts = [(b, simplify(v, depth + 1)) for b, v in e.options]
        if all(v == opts[0][1] for _, v in opts[1:]):
            return opts[0][1]
        return Phi(opts, e.slot)
    return e


def contains_slot(e: E | None, index: int) -> bool:
    if e is None:
        return False
    if isinstance(e, Slot):
        return e.index == index
    if isinstance(e, Bin):
        return contains_slot(e.left, index) or contains_slot(e.right, index)
    if isinstance(e, Un):
        return contains_slot(e.operand, index)
    if isinstance(e, Call):
        return any(contains_slot(a, index) for a in e.args)
    if isinstance(e, Index):
        return contains_slot(e.target, index) or contains_slot(e.index, index)
    if isinstance(e, Array):
        return any(contains_slot(i, index) for i in e.items)
    if isinstance(e, Phi):
        return any(contains_slot(v, index) for _, v in e.options)
    return False


def subst_slot(e: E | None, index: int, replacement: E) -> E | None:
    """Copy propagation: replace Slot(index) with `replacement`."""
    if e is None:
        return None
    if isinstance(e, Slot):
        return replacement if e.index == index else e
    if isinstance(e, Bin):
        return Bin(e.op, subst_slot(e.left, index, replacement),
                   subst_slot(e.right, index, replacement))
    if isinstance(e, Un):
        return Un(e.op, subst_slot(e.operand, index, replacement))
    if isinstance(e, Call):
        return Call(e.name, [subst_slot(a, index, replacement) for a in e.args])
    if isinstance(e, Index):
        return Index(subst_slot(e.target, index, replacement),
                     subst_slot(e.index, index, replacement))
    if isinstance(e, Array):
        return Array([subst_slot(i, index, replacement) for i in e.items])
    return e
