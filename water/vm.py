"""Water Virtual Machine: reference interpreter for Water Bytecode."""

from __future__ import annotations

import math
import sys
from typing import Any, Callable

from . import bytecode as bc


class WaterRuntimeError(bc.WaterRuntimeError):
    pass


def _truthy(v: Any) -> bool:
    if v is None or v is False or v == 0 or v == "" or v == []:
        return False
    return True


def _binop(op: int, a: Any, b: Any) -> Any:
    try:
        if op == bc.ADD:
            if isinstance(a, str) or isinstance(b, str):
                return _to_str(a) + _to_str(b)
            return a + b
        if op == bc.SUB:
            return a - b
        if op == bc.MUL:
            return a * b
        if op == bc.DIV:
            if isinstance(a, int) and isinstance(b, int) and b != 0:
                return a // b if a % b == 0 else a / b
            return a / b
        if op == bc.MOD:
            return a % b
        if op == bc.POW:
            return a ** b
        if op == bc.EQ:
            if isinstance(a, bool) != isinstance(b, bool):
                return False
            return a == b
        if op == bc.NE:
            return not _binop(bc.EQ, a, b)
        if op == bc.LT:
            return a < b
        if op == bc.LE:
            return a <= b
        if op == bc.GT:
            return a > b
        if op == bc.GE:
            return a >= b
        if op == bc.AND:
            return _truthy(a) and _truthy(b)
        if op == bc.OR:
            return _truthy(a) or _truthy(b)
        if op == bc.BIT_AND:
            return int(a) & int(b)
        if op == bc.BIT_OR:
            return int(a) | int(b)
        if op == bc.BIT_XOR:
            return int(a) ^ int(b)
        if op == bc.SHL:
            return int(a) << int(b)
        if op == bc.SHR:
            return int(a) >> int(b)
    except Exception as exc:
        raise WaterRuntimeError(f"{bc.OP_NAME[op]} failed on {a!r}, {b!r}: {exc}") from exc
    raise WaterRuntimeError(f"unknown binary opcode {op}")


def _to_str(v: Any) -> str:
    if v is None:
        return "None"
    if v is True:
        return "true"
    if v is False:
        return "false"
    return str(v)


class Builtins:
    """Names shared by all dialect frontends; aliases are resolved at compile time."""

    @staticmethod
    def make(write: Callable[[str], None]) -> dict[str, Callable[..., Any]]:
        def printer(*args: Any, newline: bool = True, sep: str = " ") -> Any:
            write(sep.join(_to_str(a) for a in args) + ("\n" if newline else ""))
            return None

        def printf(fmt: Any, *args: Any) -> Any:
            s = str(fmt)
            if args:
                try:
                    s = s % args
                except Exception:
                    s = s.format(*args)
            write(s)
            return None

        return {
            "print": lambda *a: printer(*a, newline=True),
            "println": lambda *a: printer(*a, newline=True),
            "write": lambda *a: printer(*a, newline=False),
            "printf": printf,
            "len": lambda x: len(x),
            "range": lambda *a: list(range(*[int(x) for x in a])),
            "str": _to_str,
            "int": lambda x=0: int(x),
            "float": lambda x=0.0: float(x),
            "bool": lambda x=False: _truthy(x),
            "abs": abs,
            "min": min,
            "max": max,
            "sum": sum,
            "round": lambda *a: round(*a),
            "pow": pow,
            "sqrt": math.sqrt,
            "type": lambda x: type(x).__name__,
            "ord": ord,
            "chr": chr,
            "sorted": lambda x: sorted(x),
            "reversed": lambda x: list(reversed(x)),
            "list": lambda x=(): list(x),
            "input": lambda *a: "",
            "assert": lambda cond, msg="assertion failed": None if cond else (_ for _ in ()).throw(
                WaterRuntimeError(str(msg))),
        }


def run(mod: bc.Module, entry: str = "main", args: list[Any] | None = None,
        stdout: Callable[[str], None] | None = None, step_limit: int = 2_000_000) -> Any:
    """Execute a compiled Water module. Returns the value returned by `entry`."""
    if stdout is None:
        stdout = lambda s: sys.stdout.write(s)
    builtins = Builtins.make(stdout)
    funcs = {f.name: f for f in mod.functions}
    globals_: dict[str, Any] = {}
    consts = mod.constants

    def const(i: int) -> Any:
        if not (0 <= i < len(consts)):
            raise WaterRuntimeError(f"constant index {i} out of range")
        return consts[i]

    def invoke(name: str, values: list[Any]) -> Any:
        fn = funcs.get(name)
        if fn is None:
            if name in builtins:
                return builtins[name](*values)
            raise WaterRuntimeError(f"undefined function '{name}'")
        if len(values) < fn.nparams:
            values = values + [None] * (fn.nparams - len(values))
        return _execute(fn, values[:fn.nparams] + [None] * max(0, fn.nlocals - fn.nparams))

    def _execute(fn: bc.Function, locals_: list[Any]) -> Any:
        code = fn.code
        stack: list[Any] = []
        ip = 0
        n = len(code)
        steps = 0

        def pop() -> Any:
            if not stack:
                raise WaterRuntimeError(f"stack underflow in {fn.name} at ip={ip}")
            return stack.pop()

        while 0 <= ip < n:
            steps += 1
            if steps > step_limit:
                raise WaterRuntimeError(f"step limit exceeded in {fn.name}")
            ins = code[ip]
            op = ins.op
            ip += 1
            a = ins.arg

            if op == bc.NOP:
                pass
            elif op == bc.PUSH_CONST:
                stack.append(const(a))
            elif op == bc.PUSH_TRUE:
                stack.append(True)
            elif op == bc.PUSH_FALSE:
                stack.append(False)
            elif op == bc.PUSH_NULL:
                stack.append(None)
            elif op == bc.LOAD_LOCAL:
                stack.append(locals_[a])
            elif op == bc.STORE_LOCAL:
                locals_[a] = pop()
            elif op == bc.LOAD_GLOBAL:
                stack.append(globals_.get(const(a)))
            elif op == bc.STORE_GLOBAL:
                globals_[const(a)] = pop()
            elif op == bc.DUP:
                stack.append(stack[-1])
            elif op == bc.POP:
                pop()
            elif op == bc.SWAP:
                stack[-1], stack[-2] = stack[-2], stack[-1]
            elif op in bc.BINOPS:
                b, a_val = pop(), pop()
                stack.append(_binop(op, a_val, b))
            elif op == bc.NEG:
                stack.append(-pop())
            elif op == bc.NOT:
                stack.append(not _truthy(pop()))
            elif op == bc.JMP:
                ip = a
            elif op == bc.JMP_IF_FALSE:
                if not _truthy(pop()):
                    ip = a
            elif op == bc.JMP_IF_TRUE:
                if _truthy(pop()):
                    ip = a
            elif op == bc.JMP_IF_FALSE_KEEP:
                if not _truthy(stack[-1]):
                    ip = a
                else:
                    pop()
            elif op == bc.JMP_IF_TRUE_KEEP:
                if _truthy(stack[-1]):
                    ip = a
                else:
                    pop()
            elif op == bc.CALL:
                name = str(const(a))
                argc = ins.arg2
                vals = [pop() for _ in range(argc)][::-1]
                stack.append(invoke(name, vals))
            elif op == bc.TAIL_CALL:
                name = str(const(a))
                argc = ins.arg2
                vals = [pop() for _ in range(argc)][::-1]
                fn2 = funcs.get(name)
                if fn2 is None:
                    raise WaterRuntimeError(f"undefined function '{name}'")
                fn = fn2
                locals_ = vals + [None] * max(0, fn.nlocals - fn.nparams)
                stack = []
                ip = 0
                code = fn.code
                n = len(code)
                steps = 0
            elif op == bc.RET:
                return pop() if stack else None
            elif op == bc.MAKE_ARRAY:
                vals = [pop() for _ in range(a)][::-1]
                stack.append(vals)
            elif op == bc.INDEX_GET:
                idx, arr = pop(), pop()
                if not isinstance(arr, (list, str)):
                    raise WaterRuntimeError(f"cannot index {type(arr).__name__}")
                stack.append(arr[int(idx)])
            elif op == bc.INDEX_SET:
                val, idx, arr = pop(), pop(), pop()
                arr[int(idx)] = val
                stack.append(val)
            elif op == bc.INCR_LOCAL:
                locals_[a] = _binop(bc.ADD, locals_[a], 1)
            elif op == bc.AUG_LOCAL:
                bop = ins.arg2
                v = pop()
                locals_[a] = _binop(bop, locals_[a], v)
            elif op == bc.GET_LEN:
                stack.append(len(pop()))
            elif op == bc.HALT:
                return stack[-1] if stack else None
            else:
                raise WaterRuntimeError(f"unimplemented opcode {bc.OP_NAME[op]}")
        return stack[-1] if stack else None

    return invoke(entry, list(args or []))
