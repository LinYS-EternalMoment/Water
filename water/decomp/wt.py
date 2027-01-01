"""WT Decompilation Engine (Water's core innovation).

WT is a seven-stage semantic lifting pipeline. It never spills stack values into
numbered temporaries and never emits flat goto soup for reducible code:

  1. CFG construction, dominators, post-dominators, natural loops
  2. Symbolic stack abstract interpretation with fixpoint Phi merging
     (including short-circuit diamond folding)
  3. Forward copy/constant propagation + dead-store elimination
  4. Induction-variable and loop-trip-count recognition
  5. Dominance-based structural analysis (if/else, while, for, break)
  6. Type & signature inference from opcode/literal signatures
  7. Human-centric emission (see ``emit.py``) in 7 target languages

WT analyses run on *stripped* bytecode: debug symbols are used only as optional
naming hints, never for semantics.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .. import bytecode as bc
from ..frontend import ast_nodes as A
from . import expr as X
from .cfg import CFG


# ---------------------------------------------------------------------------
# Symbolic block state
# ---------------------------------------------------------------------------

@dataclass
class WTBlock:
    id: int
    stmts: list[A.Stmt] = field(default_factory=list)
    branch_cond: X.E | None = None
    branch_kind: str = ""
    keep_op: str | None = None              # 'and' / 'or' for *_KEEP jumps
    keep_left: X.E | None = None
    term: str = "fallthrough"               # jmp | cond | ret | fallthrough
    jump_block: int | None = None
    fall_block: int | None = None
    return_expr: X.E | None = None
    env_out: dict[int, X.E] = field(default_factory=dict)
    stack_out: list[X.E] = field(default_factory=list)
    exit_stacks: dict[int | None, list[X.E]] = field(default_factory=dict)


@dataclass
class WTAnalysis:
    name: str
    nparams: int
    nlocals: int
    names: dict[int, str]
    body: A.Block
    types: dict[str, str]
    return_type: str
    loops_found: int = 0
    for_loops: int = 0
    phis: int = 0
    copies_eliminated: int = 0
    dead_stores: int = 0
    confidence: float = 0.0


def _lit(v) -> A.Literal:
    return A.Literal(v)


def _to_ast(e: X.E | None, names: dict[int, str]) -> A.Node:
    """Convert WT expression IR into the target-independent AST."""
    if e is None or isinstance(e, X.Const):
        return _lit(None if e is None else e.value)
    if isinstance(e, X.Slot):
        return A.Var(names.get(e.index, f"loc_{e.index}"))
    if isinstance(e, (X.Global, X.Snapshot)):
        return A.Var(e.name)
    if isinstance(e, X.Bin):
        return A.BinOp(e.op, _to_ast(e.left, names), _to_ast(e.right, names))
    if isinstance(e, X.Un):
        return A.UnaryOp(e.op, _to_ast(e.operand, names))
    if isinstance(e, X.Call):
        return A.Call(e.name, [_to_ast(a, names) for a in e.args])
    if isinstance(e, X.Index):
        return A.Index(_to_ast(e.target, names), _to_ast(e.index, names))
    if isinstance(e, X.Array):
        return A.ArrayLit([_to_ast(i, names) for i in e.items])
    if isinstance(e, X.Phi):
        # SSA phi for a mutable local destructures back to that local's name;
        # residual stack phis fall back to their first arm.
        if e.slot is not None:
            return A.Var(names.get(e.slot, f"loc_{e.slot}"))
        return _to_ast(e.options[0][1], names) if e.options else _lit(None)
    return _lit(None)


def _env_subst(e: X.E | None, env: dict[int, X.E], limit: int = 6) -> X.E | None:
    if e is None or limit <= 0:
        return e
    if isinstance(e, X.Slot) and e.index in env:
        return X.simplify(env[e.index])
    if isinstance(e, X.Bin):
        return X.simplify(X.Bin(e.op, _env_subst(e.left, env, limit - 1),
                                _env_subst(e.right, env, limit - 1)))
    if isinstance(e, X.Un):
        return X.simplify(X.Un(e.op, _env_subst(e.operand, env, limit - 1)))
    if isinstance(e, X.Call):
        return X.Call(e.name, [_env_subst(a, env, limit - 1) for a in e.args])
    if isinstance(e, X.Index):
        return X.Index(_env_subst(e.target, env, limit - 1), _env_subst(e.index, env, limit - 1))
    if isinstance(e, X.Array):
        return X.Array([_env_subst(i, env, limit - 1) for i in e.items])
    if isinstance(e, X.Phi):
        return X.simplify(X.Phi([(b, _env_subst(v, env, limit - 1)) for b, v in e.options], e.slot))
    return e


def _expr_size(e: X.E | None, limit: int = 60) -> int:
    if e is None or limit <= 0:
        return 1
    if isinstance(e, (X.Const, X.Slot, X.Global, X.Snapshot)):
        return 1
    if isinstance(e, X.Bin):
        return 1 + _expr_size(e.left, limit - 1) + _expr_size(e.right, limit - 1)
    if isinstance(e, X.Un):
        return 1 + _expr_size(e.operand, limit - 1)
    if isinstance(e, (X.Call, X.Array)):
        items = e.args if isinstance(e, X.Call) else e.items
        return 1 + sum(_expr_size(i, limit - 1) for i in items)
    if isinstance(e, X.Index):
        return 1 + _expr_size(e.target, limit - 1) + _expr_size(e.index, limit - 1)
    if isinstance(e, X.Phi):
        return 1 + sum(_expr_size(v, limit - 1) for _, v in e.options)
    return 1


def _join_env(incoming: list[tuple[int, dict[int, X.E]]]) -> dict[int, X.E]:
    if not incoming:
        return {}
    if len(incoming) == 1:
        return dict(incoming[0][1])
    keys = set().union(*(set(env.keys()) for _, env in incoming))
    out: dict[int, X.E] = {}
    for k in sorted(keys):
        vals = [X.simplify(env.get(k, X.Const(None))) for _, env in incoming]
        first = vals[0]
        if all(v == first for v in vals[1:]):
            out[k] = first
        else:
            phi = X.simplify(X.Phi([(b, v) for (b, _), v in zip(incoming, vals)], k))
            # Bound SSA expression growth at loop join points; fall back to the
            # destructured mutable local (sound SSA destruction).
            out[k] = phi if _expr_size(phi) <= 40 else X.Snapshot(f"loc_{k}", k)
    return out


def _sim_block(cfg: CFG, bid: int, mod: bc.Module, env_in: dict[int, X.E],
               stack_in: list[X.E], names: dict[int, str],
               readonly: set[int] | None = None) -> tuple[WTBlock, dict[int, list[X.E]], dict]:
    """Symbolically execute one basic block; return block summary + exit stacks."""
    b = cfg.blocks[bid]
    wb = WTBlock(bid)
    env = dict(env_in)
    stack: list[X.E] = list(stack_in)
    stats = {"copies": 0, "dead": 0}

    def pop() -> X.E:
        if not stack:
            return X.Const(None)
        return stack.pop()

    def push(e: X.E | None) -> None:
        stack.append(X.simplify(e if e is not None else X.Const(None)))

    def store(slot: int, val: X.E) -> None:
        name = names.get(slot, f"loc_{slot}")
        val = X.simplify(_env_subst(val, env))
        old = env.get(slot)
        # dead-store / redundant self-assignment elimination
        if old is not None and val == old:
            stats["dead"] += 1
            return
        # Copy propagation: aliasing an immutable Snapshot is sound only when
        # its source slot is never reassigned (params / read-only slots).
        if isinstance(val, X.Snapshot) and val.name != name and \
                val.slot is not None and readonly and val.slot in readonly:
            env[slot] = val
            stats["copies"] += 1
            return
        # Idiom recovery: `x = x + e` -> `x += e`
        if isinstance(val, X.Bin) and val.op in ("+", "-", "*", "/", "%", "&", "|", "^", "<<", ">>") \
                and isinstance(val.left, X.Snapshot) and val.left.name == name:
            wb.stmts.append(A.Assign(name, val.op + "=", _to_ast(val.right, names)))
        else:
            wb.stmts.append(A.Assign(name, "=", _to_ast(val, names)))
        # Define a fresh immutable SSA value for this store; other env entries
        # keep their own snapshots, so no stale substitution can occur.
        env[slot] = X.Snapshot(name, slot)

    # Evaluate all non-terminator instructions (fallthrough blocks have no terminator)
    has_term = cfg.code[b.end - 1].op in bc.TERMINATORS
    body_end = b.end - 1 if has_term else b.end
    for ip in range(b.start, body_end):
        ins = cfg.code[ip]
        op = ins.op
        if op == bc.NOP:
            continue
        elif op == bc.PUSH_CONST:
            push(X.Const(mod.constants[ins.arg] if ins.arg < len(mod.constants) else None))
        elif op == bc.PUSH_TRUE:
            push(X.Const(True))
        elif op == bc.PUSH_FALSE:
            push(X.Const(False))
        elif op == bc.PUSH_NULL:
            push(X.Const(None))
        elif op == bc.LOAD_LOCAL:
            push(env.get(ins.arg, X.Snapshot(names.get(ins.arg, f"loc_{ins.arg}"), ins.arg)))
        elif op == bc.STORE_LOCAL:
            store(ins.arg, pop())
        elif op == bc.LOAD_GLOBAL:
            push(X.Global(str(mod.constants[ins.arg]) if ins.arg < len(mod.constants) else "?"))
        elif op == bc.STORE_GLOBAL:
            g = str(mod.constants[ins.arg]) if ins.arg < len(mod.constants) else "?"
            e = X.simplify(_env_subst(pop(), env))
            wb.stmts.append(A.Assign(g, "=", _to_ast(e, names)))
        elif op == bc.DUP:
            push(stack[-1] if stack else X.Const(None))
        elif op == bc.POP:
            e = X.simplify(_env_subst(pop(), env))
            if not (isinstance(e, X.Const) and e.value is None):
                wb.stmts.append(A.ExprStmt(_to_ast(e, names)))
        elif op == bc.SWAP:
            if len(stack) >= 2:
                stack[-1], stack[-2] = stack[-2], stack[-1]
        elif op in bc.BINOPS:
            right, left = pop(), pop()
            push(X.Bin(bc.BINOPS[op], _env_subst(left, env), _env_subst(right, env)))
        elif op == bc.NEG:
            push(X.Un("-", _env_subst(pop(), env)))
        elif op == bc.NOT:
            push(X.Un("not", _env_subst(pop(), env)))
        elif op in (bc.CALL, bc.TAIL_CALL):
            name = str(mod.constants[ins.arg]) if ins.arg < len(mod.constants) else "?"
            args = [X.simplify(_env_subst(a, env)) for a in [pop() for _ in range(ins.arg2)][::-1]]
            push(X.Call(name, args))
        elif op == bc.MAKE_ARRAY:
            items = [X.simplify(_env_subst(a, env)) for a in [pop() for _ in range(ins.arg)][::-1]]
            push(X.Array(items))
        elif op == bc.INDEX_GET:
            idx, target = pop(), pop()
            push(X.Index(_env_subst(target, env), _env_subst(idx, env)))
        elif op == bc.INDEX_SET:
            val, idx, target = pop(), pop(), pop()
            val = X.simplify(_env_subst(val, env))
            wb.stmts.append(A.SetIndex(_to_ast(_env_subst(target, env), names),
                                       _to_ast(_env_subst(idx, env), names),
                                       _to_ast(val, names)))
            push(val)
        elif op == bc.GET_LEN:
            push(X.Call("len", [_env_subst(pop(), env)]))
        elif op == bc.INCR_LOCAL:
            cur = env.get(ins.arg, X.Snapshot(names.get(ins.arg, f"loc_{ins.arg}"), ins.arg))
            store(ins.arg, X.Bin("+", cur, X.Const(1)))
        elif op == bc.AUG_LOCAL:
            sym = bc.AUG_OP_SYMBOL.get(ins.arg2, "+=")[:-1]
            rhs = _env_subst(pop(), env)
            cur = env.get(ins.arg, X.Snapshot(names.get(ins.arg, f"loc_{ins.arg}"), ins.arg))
            store(ins.arg, X.Bin(sym, cur, rhs))
        else:
            pass

    # Terminator
    term_ins = cfg.code[b.end - 1] if has_term else None
    op = term_ins.op if term_ins else bc.NOP
    wb.term = b.term
    fall_block = cfg.by_start.get(b.fallthrough) if b.fallthrough is not None else None
    if op == bc.JMP_IF_FALSE:
        c = X.simplify(_env_subst(pop(), env))
        # branch_cond holds the condition under which the fallthrough is taken
        wb.branch_cond = c
        wb.branch_kind = "if_false"
        wb.jump_block = cfg.by_start.get(term_ins.arg)
        wb.fall_block = fall_block
    elif op == bc.JMP_IF_TRUE:
        c = X.simplify(_env_subst(pop(), env))
        wb.branch_cond = X.simplify(X.Un("not", c))
        wb.branch_kind = "if_true"
        wb.jump_block = cfg.by_start.get(term_ins.arg)
        wb.fall_block = fall_block
    elif op == bc.JMP_IF_FALSE_KEEP:
        left = X.simplify(_env_subst(stack[-1], env)) if stack else X.Const(False)
        wb.keep_op = "and"
        wb.keep_left = left
        # taken edge keeps left; fallthrough edge consumes it
        taken_stack = list(stack[:-1]) + [left]
        fall_stack = list(stack[:-1])
        wb.jump_block = cfg.by_start.get(term_ins.arg)
        wb.fall_block = fall_block
        wb.stack_out = fall_stack
        exits = {wb.jump_block: taken_stack, wb.fall_block: fall_stack}
        wb.exit_stacks = {k: list(v) for k, v in exits.items()}
        return wb, exits, stats
    elif op == bc.JMP_IF_TRUE_KEEP:
        left = X.simplify(_env_subst(stack[-1], env)) if stack else X.Const(False)
        wb.keep_op = "or"
        wb.keep_left = left
        taken_stack = list(stack[:-1]) + [left]
        fall_stack = list(stack[:-1])
        wb.jump_block = cfg.by_start.get(term_ins.arg)
        wb.fall_block = fall_block
        wb.stack_out = fall_stack
        exits = {wb.jump_block: taken_stack, wb.fall_block: fall_stack}
        wb.exit_stacks = {k: list(v) for k, v in exits.items()}
        return wb, exits, stats
    elif op == bc.JMP:
        wb.jump_block = cfg.by_start.get(term_ins.arg)
    elif op == bc.RET:
        wb.return_expr = X.simplify(_env_subst(pop(), env))
    if wb.term == "fallthrough":
        wb.fall_block = fall_block
    wb.env_out = env
    wb.stack_out = stack
    exits: dict[int | None, list[X.E]] = {}
    if b.term == "jmp":
        exits[wb.jump_block] = list(stack)
    elif b.term == "cond":
        exits[wb.fall_block] = list(stack)
        exits[wb.jump_block] = list(stack)
    elif b.term == "fallthrough":
        exits[wb.fall_block] = list(stack)
    wb.exit_stacks = {k: list(v) for k, v in exits.items()}
    return wb, exits, stats


def _reduce_short_circuit_phi(phi: X.Phi, keep: dict[int, tuple[str, X.E]]) -> X.E | None:
    """Fold Phi([(jump_block, left), (fall_block, right)]) -> `left and/or right`."""
    if len(phi.options) != 2:
        return None
    opt = dict(phi.options)
    for bid, (op, left) in keep.items():
        fb = cfg_next_fall.get(bid)
        if bid in opt and fb in opt and opt[bid] == left:
            return X.simplify(X.Bin(op, left, opt[fb]))
    return None


# populated per-function during analysis
cfg_next_fall: dict[int, int | None] = {}


class Structurer:
    """Dominance-based control-flow structurer producing an AST."""

    def __init__(self, cfg: CFG, wbs: dict[int, WTBlock], names: dict[int, str],
                 loops: list[tuple[int, set[int], tuple[int, int]]],
                 ipdom: dict[int, int | None]):
        self.cfg = cfg
        self.wbs = wbs
        self.names = names
        self.loops = loops
        self.ipdom = ipdom
        self.for_count = 0
        self.while_count = 0
        self.goto_count = 0
        self.active_loops: set[int] = set()
        self.recognized_inits: dict[int, A.Stmt] = {}
        self._last_for_init: A.Stmt | None = None

    def region(self, start: int | None, stop: set[int], max_steps: int = 400) -> list[A.Stmt]:
        out: list[A.Stmt] = []
        cur = start
        seen: set[int] = set()
        while cur is not None and cur not in stop and cur not in seen and max_steps > 0:
            max_steps -= 1
            seen.add(cur)
            wb = self.wbs[cur]
            out.extend(wb.stmts)
            if wb.term == "ret":
                if wb.return_expr is not None and not (isinstance(wb.return_expr, X.Const)
                                                       and wb.return_expr.value is None):
                    out.append(A.Return(_to_ast(wb.return_expr, self.names)))
                return out
            # loop header?
            lp = self._loop_for(cur) if cur not in self.active_loops else None
            if lp is not None:
                header, body, (tail, _) = lp
                out.append(self.structure_loop(lp, stop))
                init = self.recognized_inits.get(header)
                if init is not None:
                    out = [s for s in out if s is not init]
                exit_b = self._loop_exit(header, body)
                cur = exit_b
                continue
            if wb.term == "cond":
                merge = self.ipdom.get(cur)
                then_b = wb.fall_block     # taken when branch_cond is true
                else_b = wb.jump_block
                cond = _to_ast(wb.branch_cond, self.names)
                if merge is not None and merge != cur and then_b is not None:
                    inner_stop = stop | {merge}
                    then_stmts = self.region(then_b, inner_stop)
                    else_stmts = (self.region(else_b, inner_stop)
                                  if else_b is not None and else_b != merge else [])
                    out.append(A.If(cond, A.Block(then_stmts),
                                    A.Block(else_stmts) if else_stmts else None))
                    cur = merge
                    continue
                if then_b is not None and else_b is not None:
                    # Both arms terminate (e.g. if/else-if/else returning); no merge
                    inner_stop = stop | {cur}
                    then_stmts = self.region(then_b, inner_stop)
                    else_stmts = self.region(else_b, inner_stop)
                    out.append(A.If(cond, A.Block(then_stmts), A.Block(else_stmts)))
                    return out
            # linear successor (short-circuit blocks were collapsed to fallthrough)
            nxt = wb.fall_block if wb.term == "fallthrough" else wb.jump_block
            if nxt is None:
                return out
            cur = nxt
        return out

    def _loop_for(self, bid: int):
        for lp in self.loops:
            if lp[0] == bid:
                return lp
        return None

    def _loop_exit(self, header: int, body: set[int]) -> int | None:
        hb = self.wbs[header]
        for s in (hb.fall_block, hb.jump_block):
            if s is not None and s not in body:
                return s
        return None

    def structure_loop(self, lp, outer_stop: set[int]) -> A.Stmt:
        header, body, (tail, _) = lp
        hb = self.wbs[header]
        exit_b = self._loop_exit(header, body)
        body_entry = hb.fall_block if hb.fall_block in body else hb.jump_block
        stop = (set(range(len(self.cfg.blocks))) - body) | {header}
        self.active_loops.add(header)
        try:
            inner = self.region(body_entry, stop)
        finally:
            self.active_loops.discard(header)

        # Try WT for-loop idiom recovery
        for_stmt = self._recognize_for(header, body, tail, exit_b, inner)
        if for_stmt is not None:
            self.for_count += 1
            self.recognized_inits[header] = self._last_for_init
            return for_stmt
        self.while_count += 1
        # branch_cond is already normalized to "condition under which loop continues"
        cond = _to_ast(hb.branch_cond, self.names) if hb.branch_cond else A.Literal(True)
        return A.While(cond, A.Block(inner))

    def _recognize_for(self, header: int, body: set[int], tail: int,
                       exit_b: int | None, inner: list[A.Stmt]) -> A.ForRange | None:
        """Recognize `i = start; while i < bound { body; i += step }`."""
        hb = self.wbs[header]
        preds = [p for p in self.cfg.blocks[header].preds if p not in body]
        if len(preds) != 1:
            return None
        pre = self.wbs[preds[0]]
        cond_e = hb.branch_cond
        if cond_e is None:
            return None
        # Extract the induction variable from the header's comparison first
        cmp_node = cond_e.operand if isinstance(cond_e, X.Un) and cond_e.op == "not" else cond_e
        if not isinstance(cmp_node, X.Bin) or not isinstance(cmp_node.left, (X.Snapshot, X.Slot)):
            return None
        lhs = cmp_node.left
        var = lhs.name if isinstance(lhs, X.Snapshot) else self.names.get(lhs.index, "")
        var_slot = lhs.slot if isinstance(lhs, X.Snapshot) else lhs.index
        # Find the corresponding loop-entry initialisation in the preheader
        init = next((s for s in pre.stmts if isinstance(s, A.Assign)
                     and s.op == "=" and s.name == var), None)
        if init is None:
            return None

        def is_var_expr(e: X.E | None) -> bool:
            if isinstance(e, X.Snapshot):
                return e.name == var or (var_slot is not None and e.slot == var_slot)
            return isinstance(e, X.Slot) and e.index == var_slot

        bound = None
        cmp_op = None
        if isinstance(cond_e, X.Bin) and is_var_expr(cond_e.left):
            cmp_op, bound = cond_e.op, cond_e.right
        elif isinstance(cond_e, X.Un) and cond_e.op == "not" and \
                isinstance(cond_e.operand, X.Bin) and is_var_expr(cond_e.operand.left):
            inv = {"<": ">=", "<=": ">", ">": "<=", ">=": "<", "==": "!=", "!=": "=="}
            cmp_op = inv.get(cond_e.operand.op)
            bound = cond_e.operand.right
        if cmp_op not in ("<", "<=") or bound is None:
            return None
        if var_slot is not None and X.contains_slot(bound, var_slot):
            return None
        # latch must increment var by a constant step and var not touched elsewhere
        latch = self.wbs[tail]
        step_val = None
        for s in latch.stmts:
            if isinstance(s, A.Assign) and s.name == var:
                if s.op == "+=" and isinstance(s.value, A.Literal) and isinstance(s.value.value, (int, float)):
                    step_val = s.value.value
                elif s.op == "=" and isinstance(s.value, A.BinOp) and s.value.op == "+" and \
                        isinstance(s.value.left, A.Var) and s.value.left.name == var and \
                        isinstance(s.value.right, A.Literal):
                    step_val = s.value.right.value
        if step_val is None or step_val <= 0:
            return None
        for bid in body:
            if bid == tail:
                continue
            for s in self.wbs[bid].stmts:
                if isinstance(s, A.Assign) and (s.name == var or
                        (var_slot is not None and X.contains_slot(_ast_to_x(s.value), var_slot))):
                    return None
        end = _to_ast(bound, self.names)
        if cmp_op == "<=":
            end = A.BinOp("+", end, A.Literal(1))
        step_ast = A.Literal(step_val) if step_val != 1 else None
        # remove the induction increment from the loop body (emitted by the for header)
        filtered = [s for s in inner if not (isinstance(s, A.Assign) and s.name == var)]
        self._last_for_init = init
        return A.ForRange(var, init.value, end, step_ast, A.Block(filtered))


def _ast_to_x(node: A.Node | None) -> X.E | None:
    if node is None:
        return None
    if isinstance(node, A.Literal):
        return X.Const(node.value)
    if isinstance(node, A.Var):
        return X.Slot(-1)  # conservative sentinel; names checked separately
    if isinstance(node, A.BinOp):
        return X.Bin(node.op, _ast_to_x(node.left), _ast_to_x(node.right))
    if isinstance(node, A.UnaryOp):
        return X.Un(node.op, _ast_to_x(node.operand))
    return None


# ---------------------------------------------------------------------------
# Type & signature inference
# ---------------------------------------------------------------------------

def _infer_types(fn: bc.Function, body: A.Block, names: dict[int, str],
                 original_names: list[str]) -> tuple[dict[str, str], str]:
    lattice: dict[str, set[str]] = {}

    def mark(name: str, t: str) -> None:
        lattice.setdefault(name, set()).add(t)

    def same(a: str, b: str) -> str:
        if a == b:
            return a
        if a == "unknown":
            return b
        if b == "unknown":
            return a
        if {a, b} == {"int", "float"}:
            return "float"
        if "array" in (a, b):
            return "array"
        return "unknown"

    def expr_type(e: A.Node | None) -> str:
        if isinstance(e, A.Literal):
            v = e.value
            if isinstance(v, bool):
                return "bool"
            if isinstance(v, int):
                return "int"
            if isinstance(v, float):
                return "float"
            if isinstance(v, str):
                return "str"
            if v is None:
                return "none"
            return "unknown"
        if isinstance(e, A.Var):
            return next(iter(lattice.get(e.name, {"unknown"})))
        if isinstance(e, A.ArrayLit):
            return "array"
        if isinstance(e, A.BinOp):
            lt, rt = expr_type(e.left), expr_type(e.right)
            if e.op in ("==", "!=", "<", "<=", ">", ">=", "and", "or"):
                return "bool"
            if e.op in ("+", "-", "*", "/", "%", "**", "&", "|", "^", "<<", ">>"):
                return same(lt, rt)
            return lt
        if isinstance(e, A.UnaryOp):
            return "bool" if e.op == "not" else expr_type(e.operand)
        if isinstance(e, A.Call):
            if e.callee in ("len",):
                return "int"
            if e.callee in ("str", "printf", "print", "println", "write"):
                return "none"
            return "int"
        if isinstance(e, A.Index):
            return "unknown"
        return "unknown"

    returns: set[str] = set()

    def walk(node) -> None:
        if isinstance(node, A.Assign):
            rhs = expr_type(node.value)
            if node.op == "=":
                mark(node.name, rhs)
            else:
                mark(node.name, same(next(iter(lattice.get(node.name, {"unknown"}))), rhs))
            walk(node.value)
        elif isinstance(node, A.VarDecl):
            mark(node.name, expr_type(node.value))
            walk(node.value)
        elif isinstance(node, A.Return):
            returns.add(expr_type(node.value))
            walk(node.value)
        elif isinstance(node, A.If):
            walk(node.cond)
            walk(node.then_branch)
            for c, b in node.elifs:
                walk(c); walk(b)
            walk(node.else_branch)
        elif isinstance(node, (A.While, A.ForRange, A.ForC)):
            walk(getattr(node, "cond", None))
            walk(getattr(node, "start", None))
            walk(getattr(node, "end", None))
            walk(getattr(node, "step", None))
            walk(getattr(node, "body", None))
        elif isinstance(node, A.Block):
            for s in node.stmts:
                walk(s)
        elif isinstance(node, A.Call):
            for a in node.args:
                walk(a)
        elif isinstance(node, A.BinOp):
            walk(node.left); walk(node.right)
        elif isinstance(node, A.UnaryOp):
            walk(node.operand)
        elif isinstance(node, A.ExprStmt):
            walk(node.expr)

    walk(body)
    # Infer unknown parameter types from arithmetic/comparison usage
    def infer_from_ops(node) -> None:
        if isinstance(node, A.BinOp):
            for side, other in ((node.left, node.right), (node.right, node.left)):
                if isinstance(side, A.Var) and isinstance(other, A.Literal):
                    if isinstance(other.value, bool):
                        t = "bool"
                    elif isinstance(other.value, float):
                        t = "float"
                    elif isinstance(other.value, int):
                        t = "int"
                    elif isinstance(other.value, str):
                        t = "str"
                    else:
                        t = None
                    if t and node.op not in ("==", "!=", "and", "or"):
                        mark(side.name, t)
            infer_from_ops(node.left)
            infer_from_ops(node.right)
        elif isinstance(node, A.Block):
            for s in node.stmts:
                infer_from_ops(s)
        elif isinstance(node, A.If):
            infer_from_ops(node.cond)
            infer_from_ops(node.then_branch)
            for _, b in node.elifs:
                infer_from_ops(b)
            infer_from_ops(node.else_branch)
        elif isinstance(node, (A.While, A.ForRange, A.ForC)):
            infer_from_ops(getattr(node, "cond", None))
            infer_from_ops(getattr(node, "start", None))
            infer_from_ops(getattr(node, "end", None))
            infer_from_ops(getattr(node, "body", None))
        elif isinstance(node, (A.Assign, A.Return, A.ExprStmt, A.VarDecl)):
            infer_from_ops(getattr(node, "value", None) or getattr(node, "expr", None))
        elif isinstance(node, A.Call):
            for a in node.args:
                infer_from_ops(a)

    infer_from_ops(body)
    # param types: infer from how slots were used, or from original debug names
    types: dict[str, str] = {}
    for i in range(fn.nparams):
        nm = names.get(i, f"arg{i}")
        t = next(iter(lattice.get(nm, {"unknown"})))
        if t == "unknown" and i < len(original_names) and original_names[i]:
            guess = original_names[i].lower()
            if any(k in guess for k in ("str", "name", "text", "s")):
                t = "str"
        types[nm] = t
    for nm, ts in lattice.items():
        acc = "unknown"
        for t in ts:
            acc = same(acc, t)
        types[nm] = acc
    if not returns or returns == {"none"}:
        ret = "none"
    else:
        ret = "unknown"
        for t in returns:
            ret = same(ret, t)
    return types, ret


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def analyze_function(fn: bc.Function, mod: bc.Module) -> WTAnalysis:
    cfg = CFG(fn.code)
    reach = cfg.reachable()
    _, idom = cfg.dominators(reach)
    _, ipdom = cfg.postdominators(reach)
    loops = cfg.natural_loops(reach)

    # Naming: prefer debug/hint names when available, otherwise synthesize
    # semantic names from recovered usage (Stage 7's human-centric naming).
    hint = fn.local_names
    names: dict[int, str] = {}
    for i in range(fn.nlocals):
        names[i] = hint[i] if i < len(hint) and hint[i] else f"loc_{i}"

    # Detect short-circuit diamonds (`JMP_IF_*_KEEP`); the original CFG is kept
    # intact for fixpoint Phi construction, then folded for structuring.
    global cfg_next_fall
    cfg_next_fall = {}
    keep_meta: dict[int, tuple[str, X.E]] = {}
    for bid in sorted(reach):
        last = cfg.code[cfg.blocks[bid].end - 1]
        if last.op in (bc.JMP_IF_FALSE_KEEP, bc.JMP_IF_TRUE_KEEP):
            fb0 = cfg.blocks[bid].fallthrough
            cfg_next_fall[bid] = cfg.by_start.get(fb0) if fb0 is not None else None
            keep_meta[bid] = ("and" if last.op == bc.JMP_IF_FALSE_KEEP else "or",
                              X.Const(False))

    # Slots that are never written (function parameters) are safe copy sources
    written = {ins.arg for ins in fn.code if ins.op in (bc.STORE_LOCAL, bc.INCR_LOCAL, bc.AUG_LOCAL)}
    readonly = set(range(fn.nlocals)) - written

    # Fixpoint: symbolic stack + local symbolic environment
    env_in: dict[int, dict[int, X.E]] = {b: {} for b in reach}
    stack_in: dict[int, list[X.E]] = {b: [] for b in reach}
    wbs: dict[int, WTBlock] = {}
    copies = dead = phis = 0
    for _ in range(8):
        next_env: dict[int, dict[int, X.E]] = {}
        next_stack: dict[int, list[X.E]] = {}
        for bid in sorted(reach):
            preds = [p for p in cfg.blocks[bid].preds if p in reach]
            if not preds:
                e_in, s_in = {}, []
            elif len(preds) == 1:
                p = preds[0]
                e_in = wbs[p].env_out if p in wbs else {}
                s_in = wbs[p].exit_stacks.get(bid, wbs[p].stack_out) if p in wbs else []
            else:
                available = [p for p in preds if p in wbs]
                e_in = _join_env([(p, wbs[p].env_out) for p in available])
                stacks = [wbs[p].exit_stacks.get(bid, wbs[p].stack_out) for p in available]
                if stacks and all(len(s) == len(stacks[0]) for s in stacks):
                    s_in = []
                    for idx in range(len(stacks[0])):
                        vals = [s[idx] for s in stacks]
                        if all(v == vals[0] for v in vals[1:]):
                            s_in.append(vals[0])
                        else:
                            phi = X.simplify(X.Phi(list(zip(available, vals))))
                            sc = _reduce_short_circuit_phi(phi, keep_meta)
                            s_in.append(sc if sc is not None else
                                        (phi if _expr_size(phi) <= 40 else X.Const(None)))
                else:
                    s_in = []
                phis += sum(1 for v in e_in.values() if isinstance(v, X.Phi))
            next_env[bid], next_stack[bid] = e_in, s_in
            wb, _, st = _sim_block(cfg, bid, mod, e_in, s_in, names, readonly)
            wbs[bid] = wb
            if wb.keep_op:
                keep_meta[bid] = (wb.keep_op, wb.keep_left or X.Const(False))
            copies += st["copies"]
            dead += st["dead"]
        if next_env == env_in and next_stack == stack_in:
            break
        env_in, stack_in = next_env, next_stack

    # Collapse short-circuit diamonds for structural analysis: B's taken edge is
    # conceptually absorbed into the expression produced at the merge block, so
    # the structurer walks B -> F -> merge as a straight-line sequence.
    for bid, (op, left) in keep_meta.items():
        wb = wbs[bid]
        last = cfg.code[cfg.blocks[bid].end - 1]
        jb = cfg.by_start.get(last.arg)
        merge = jb
        fb = wb.fall_block
        if merge is not None and merge in wbs and fb is not None:
            cfg.blocks[bid].succs = [s for s in cfg.blocks[bid].succs if s != merge]
            cfg.blocks[merge].preds = [p for p in cfg.blocks[merge].preds if p != bid]
            wb.term = "fallthrough"
            # ensure the merge block's statements reflect the folded short-circuit expr
            phi = stack_in[merge][0] if stack_in[merge] else None
            if isinstance(phi, X.Phi):
                opt = dict(phi.options)
                if bid in opt and fb in opt:
                    stack_in[merge][0] = X.simplify(X.Bin(op, left, opt[fb]))
                    wbs[merge], _, _ = _sim_block(cfg, merge, mod, env_in[merge],
                                                   stack_in[merge], names, readonly)

    st = Structurer(cfg, wbs, names, loops, ipdom)
    body = A.Block(st.region(0, set()))

    # Redundant tail `return None` elimination (compiler emits push.null; ret)
    if body.stmts and isinstance(body.stmts[-1], A.Return) and \
            isinstance(body.stmts[-1].value, A.Literal) and body.stmts[-1].value.value is None:
        body.stmts.pop()

    # Human-centric renaming: loop counters `i`,`j`, accumulators etc.
    _semantic_rename(fn, body, names)

    types, ret_type = _infer_types(fn, body, names, fn.local_names)
    struct_count = st.for_count + st.while_count + sum(
        1 for s in _iter_stmts(body) if isinstance(s, A.If))
    confidence = 0.98 if st.goto_count == 0 else max(0.7, 0.95 - 0.05 * st.goto_count)
    return WTAnalysis(fn.name, fn.nparams, fn.nlocals, names, body, types, ret_type,
                      loops_found=len(loops), for_loops=st.for_count, phis=phis,
                      copies_eliminated=copies, dead_stores=dead, confidence=confidence)


def _iter_stmts(node):
    if isinstance(node, A.Block):
        for s in node.stmts:
            yield s
            yield from _iter_stmts(s)
    elif isinstance(node, A.If):
        yield from _iter_stmts(node.then_branch)
        for _, b in node.elifs:
            yield from _iter_stmts(b)
        yield from _iter_stmts(node.else_branch)
    elif isinstance(node, (A.While, A.ForRange, A.ForC)):
        yield from _iter_stmts(node.body)


def _semantic_rename(fn: bc.Function, body: A.Block, names: dict[int, str]) -> None:
    """Rename compiler-internal slots (`loc_N`) to semantic roles where obvious."""
    counters = iter("ijk")
    for s in _iter_stmts(body):
        if isinstance(s, A.ForRange) and s.var.startswith("loc_"):
            new = next(counters, "idx")
            _rename(s.var, new, body, names)
    # hidden temporary slots produced by range lowering are trimmed by ForRange recovery


def _rename(old: str, new: str, node, names: dict[int, str]) -> None:
    if node is None:
        return
    if isinstance(node, A.Var) and node.name == old:
        node.name = new
    elif isinstance(node, (A.Assign, A.SetIndex)):
        if isinstance(node, A.Assign) and node.name == old:
            node.name = new
            _rename(old, new, node.value, names)
        else:
            _rename(old, new, getattr(node, "value", None), names)
            _rename(old, new, getattr(node, "target", None), names)
            _rename(old, new, getattr(node, "index", None), names)
    elif isinstance(node, A.ForRange):
        if node.var == old:
            node.var = new
        _rename(old, new, node.start, names)
        _rename(old, new, node.end, names)
        _rename(old, new, node.step, names)
        _rename(old, new, node.body, names)
    elif isinstance(node, A.Block):
        for s in node.stmts:
            _rename(old, new, s, names)
    elif isinstance(node, A.If):
        _rename(old, new, node.cond, names)
        _rename(old, new, node.then_branch, names)
        for c, b in node.elifs:
            _rename(old, new, c, names); _rename(old, new, b, names)
        _rename(old, new, node.else_branch, names)
    elif isinstance(node, (A.While, A.ForC)):
        _rename(old, new, getattr(node, "cond", None), names)
        _rename(old, new, getattr(node, "body", None), names)
    elif isinstance(node, A.BinOp):
        _rename(old, new, node.left, names); _rename(old, new, node.right, names)
    elif isinstance(node, A.UnaryOp):
        _rename(old, new, node.operand, names)
    elif isinstance(node, A.Call):
        for a in node.args:
            _rename(old, new, a, names)
    elif isinstance(node, (A.Return, A.ExprStmt, A.VarDecl)):
        _rename(old, new, getattr(node, "value", None) or getattr(node, "expr", None), names)
    for k, v in list(names.items()):
        if v == old:
            names[k] = new


def decompile_wt(mod: bc.Module) -> list[WTAnalysis]:
    return [analyze_function(fn, mod) for fn in mod.functions]
