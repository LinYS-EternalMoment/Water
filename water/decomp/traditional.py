"""Traditional decompiler: linear sweep + complete temp spilling + flat gotos.

This is the deliberately naive baseline that Water contrasts against WT:

* linear sweep over the byte stream (includes unreachable bytes)
* no CFG, no dominators, no SSA, no liveness, no type inference
* every stack slot is spilled into a fresh numbered temporary ``vN``
* fused instructions (``incr.local``, ``aug.local``) are expanded into 3-4
  redundant micro-statements
* every control-flow edge becomes an explicit ``goto`` and label

The output is faithful to classic naive decompilation: correct in spirit,
hostile to human readers.
"""

from __future__ import annotations

from dataclasses import dataclass

from .. import bytecode as bc


@dataclass
class DecompileResult:
    code: str
    metrics: dict[str, int]


def _lit(v) -> str:
    if v is None:
        return "NULL"
    if v is True:
        return "1"
    if v is False:
        return "0"
    if isinstance(v, str):
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return repr(v)


def decompile_traditional(mod: bc.Module) -> DecompileResult:
    out: list[str] = [
        "/* ================================================================",
        " * Water Traditional Decompiler (linear sweep / temp-spill baseline)",
        " * No CFG, no SSA, no loop structuring, no dead-code elimination.",
        " * ================================================================ */",
    ]
    total_lines = 0
    total_temps = 0
    total_gotos = 0
    total_copies = 0

    for fn in mod.functions:
        temps = 0
        gotos = 0
        copies = 0
        body: list[str] = []
        stack: list[str] = []
        targets = {ins.arg for ins in fn.code if ins.op in bc.JUMPS}

        def newtemp() -> str:
            nonlocal temps
            name = f"v{temps}"
            temps += 1
            return name

        def pop() -> str:
            if not stack:
                return "NULL /* stack underflow */"
            return stack.pop()

        def emit(s: str) -> None:
            body.append("    " + s)

        params = ", ".join(f"int loc_{i}" for i in range(fn.nparams))
        out.append("")
        out.append(f"void fn_{fn.name}({params}) {{")

        for ip, ins in enumerate(fn.code):
            if ip in targets:
                body.append(f"L_{ip:04d}:")
            op = ins.op
            if op == bc.NOP:
                emit("/* nop */")
            elif op == bc.PUSH_CONST:
                t = newtemp()
                emit(f"{t} = {_lit(mod.constants[ins.arg]) if ins.arg < len(mod.constants) else 'NULL'};")
                stack.append(t)
            elif op == bc.PUSH_TRUE:
                t = newtemp()
                emit(f"{t} = 1;")
                stack.append(t)
            elif op == bc.PUSH_FALSE:
                t = newtemp()
                emit(f"{t} = 0;")
                stack.append(t)
            elif op == bc.PUSH_NULL:
                t = newtemp()
                emit(f"{t} = NULL;")
                stack.append(t)
            elif op == bc.LOAD_LOCAL:
                t = newtemp()
                emit(f"{t} = loc_{ins.arg};")
                copies += 1
                stack.append(t)
            elif op == bc.STORE_LOCAL:
                v = pop()
                emit(f"loc_{ins.arg} = {v};")
                copies += 1
            elif op == bc.LOAD_GLOBAL:
                t = newtemp()
                g = mod.constants[ins.arg] if ins.arg < len(mod.constants) else "?"
                emit(f'{t} = global_{g};')
                stack.append(t)
            elif op == bc.STORE_GLOBAL:
                g = mod.constants[ins.arg] if ins.arg < len(mod.constants) else "?"
                emit(f"global_{g} = {pop()};")
            elif op == bc.DUP:
                t = newtemp()
                emit(f"{t} = {stack[-1] if stack else 'NULL'};")
                copies += 1
                stack.append(t)
            elif op == bc.POP:
                emit(f"{newtemp()} = {pop()}; /* discarded */")
                copies += 1
            elif op == bc.SWAP:
                a, b = pop(), pop()
                t = newtemp()
                emit(f"{t} = {a};")
                emit(f"{a} = {b};")
                emit(f"{b} = {t};")
                stack += [a, b]
            elif op in bc.BINOPS:
                b, a = pop(), pop()
                t = newtemp()
                sym = "&&" if bc.BINOPS[op] == "and" else "||" if bc.BINOPS[op] == "or" else bc.BINOPS[op]
                emit(f"{t} = {a} {sym} {b};")
                stack.append(t)
            elif op == bc.NEG:
                t = newtemp()
                emit(f"{t} = -{pop()};")
                stack.append(t)
            elif op == bc.NOT:
                t = newtemp()
                emit(f"{t} = !{pop()};")
                stack.append(t)
            elif op == bc.JMP:
                emit(f"goto L_{ins.arg:04d};")
                gotos += 1
            elif op == bc.JMP_IF_FALSE:
                v = pop()
                emit(f"if (!({v})) goto L_{ins.arg:04d};")
                gotos += 1
            elif op == bc.JMP_IF_TRUE:
                v = pop()
                emit(f"if (({v})) goto L_{ins.arg:04d};")
                gotos += 1
            elif op == bc.JMP_IF_FALSE_KEEP:
                v = stack[-1] if stack else "NULL"
                t = newtemp()
                emit(f"{t} = {v};")
                emit(f"if (!({t})) goto L_{ins.arg:04d};")
                emit(f"{newtemp()} = {pop()}; /* consumed on fallthrough */")
                gotos += 1
            elif op == bc.JMP_IF_TRUE_KEEP:
                v = stack[-1] if stack else "NULL"
                t = newtemp()
                emit(f"{t} = {v};")
                emit(f"if (({t})) goto L_{ins.arg:04d};")
                emit(f"{newtemp()} = {pop()}; /* consumed on fallthrough */")
                gotos += 1
            elif op in (bc.CALL, bc.TAIL_CALL):
                name = mod.constants[ins.arg] if ins.arg < len(mod.constants) else "?"
                args = [pop() for _ in range(ins.arg2)][::-1]
                t = newtemp()
                emit(f'{t} = call_{str(name).replace(".", "_")}({", ".join(args)});')
                stack.append(t)
            elif op == bc.RET:
                emit(f"return {pop()};")
            elif op == bc.MAKE_ARRAY:
                args = [pop() for _ in range(ins.arg)][::-1]
                t = newtemp()
                emit(f"{t} = array({', '.join(args)});")
                stack.append(t)
            elif op == bc.INDEX_GET:
                idx, arr = pop(), pop()
                t = newtemp()
                emit(f"{t} = index({arr}, {idx});")
                stack.append(t)
            elif op == bc.INDEX_SET:
                val, idx, arr = pop(), pop(), pop()
                t = newtemp()
                emit(f"{t} = set_index({arr}, {idx}, {val});")
                stack.append(t)
            elif op == bc.INCR_LOCAL:
                t1 = newtemp()
                t2 = newtemp()
                emit(f"{t1} = loc_{ins.arg};")
                emit(f"{t2} = {t1} + 1;")
                emit(f"loc_{ins.arg} = {t2};")
                copies += 3
            elif op == bc.AUG_LOCAL:
                v = pop()
                t1 = newtemp()
                t2 = newtemp()
                emit(f"{t1} = loc_{ins.arg};")
                emit(f"{t2} = {t1} {bc.AUG_OP_SYMBOL.get(ins.arg2, '?=')[:-1]} {v};")
                emit(f"loc_{ins.arg} = {t2};")
                copies += 3
            elif op == bc.GET_LEN:
                t = newtemp()
                emit(f"{t} = length({pop()});")
                stack.append(t)
            elif op == bc.HALT:
                emit("halt;")
            else:
                emit(f"/* unknown opcode {op} */")

        if temps:
            names = ", ".join(f"v{i}" for i in range(temps))
            body.insert(0, f"    int {names};  /* all temporaries, none eliminated */")
        out.extend(body)
        out.append("}")
        total_lines += len(body) + 2
        total_temps += temps
        total_gotos += gotos
        total_copies += copies

    text = "\n".join(out) + "\n"
    return DecompileResult(text, {
        "lines": len(text.splitlines()),
        "temps": total_temps,
        "gotos": total_gotos,
        "redundant_copies": total_copies,
        "structures": 0,
    })
