"""Water Bytecode (WBC v1): ISA definition, binary codec and disassembler.

The ISA is deliberately small, stack based and *semantically transparent*:
every instruction has a single, unambiguous stack effect and a fixed encoding.
That property is what makes both Water's traditional decompiler and the WT
pipeline possible on stripped binaries (no debug symbols required).

Binary layout (little endian)::

    magic      8s  b"WATERBC1"
    version    H   1
    flags      H   bit0 = debug symbols present
    4 sections: 4s tag + I length + payload
      CONST  u16 count; records: u8 type + payload
      CODE   u16 count; records: u16 name_idx, u16 nparams, u16 nlocals,
                                 u32 code_len, raw code bytes
      SYM    u16 nfuncs; records: u16 nlocals, then nlocals (u16 len + utf8)
      META   u16 count; (u16 klen + k, u16 vlen + v)*
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import Any

MAGIC = b"WATERBC1"
VERSION = 1

# --- opcodes ---------------------------------------------------------------

OPCODES: list[tuple[str, int, int]] = []
# (name, operand_bytes, stack_delta)  stack_delta = pops - pushes


def _op(name: str, operand_bytes: int = 0, stack_delta: int = 0) -> int:
    code = len(OPCODES)
    OPCODES.append((name, operand_bytes, stack_delta))
    return code


NOP = _op("nop")
PUSH_CONST = _op("push.const", 2, -1)
PUSH_TRUE = _op("push.true", 0, -1)
PUSH_FALSE = _op("push.false", 0, -1)
PUSH_NULL = _op("push.null", 0, -1)
LOAD_LOCAL = _op("load.local", 2, -1)
STORE_LOCAL = _op("store.local", 2, 1)
LOAD_GLOBAL = _op("load.global", 2, -1)
STORE_GLOBAL = _op("store.global", 2, 1)
DUP = _op("dup", 0, -1)
POP = _op("pop", 0, 1)
SWAP = _op("swap", 0, 0)

ADD = _op("add", 0, 1)
SUB = _op("sub", 0, 1)
MUL = _op("mul", 0, 1)
DIV = _op("div", 0, 1)
MOD = _op("mod", 0, 1)
POW = _op("pow", 0, 1)
EQ = _op("eq", 0, 1)
NE = _op("ne", 0, 1)
LT = _op("lt", 0, 1)
LE = _op("le", 0, 1)
GT = _op("gt", 0, 1)
GE = _op("ge", 0, 1)
AND = _op("and", 0, 1)
OR = _op("or", 0, 1)
BIT_AND = _op("bitand", 0, 1)
BIT_OR = _op("bitor", 0, 1)
BIT_XOR = _op("bitxor", 0, 1)
SHL = _op("shl", 0, 1)
SHR = _op("shr", 0, 1)
NEG = _op("neg", 0, 0)
NOT = _op("not", 0, 0)

JMP = _op("jmp", 2, 0)
JMP_IF_FALSE = _op("jmp.if_false", 2, 1)
JMP_IF_TRUE = _op("jmp.if_true", 2, 1)
# short-circuit jumps: keep the tested value on the stack when jumping
JMP_IF_FALSE_KEEP = _op("jmp.if_false.keep", 2, 0)
JMP_IF_TRUE_KEEP = _op("jmp.if_true.keep", 2, 0)

CALL = _op("call", 4, 0)          # operand: u16 name_idx, u16 argc
TAIL_CALL = _op("tailcall", 4, 0)
RET = _op("ret", 0, 1)
MAKE_ARRAY = _op("make.array", 2, -1)
INDEX_GET = _op("index.get", 0, 1)
INDEX_SET = _op("index.set", 0, -2)   # arr, idx, val -> val
INCR_LOCAL = _op("incr.local", 2, 0)  # local[slot] += 1
AUG_LOCAL = _op("aug.local", 4, 0)    # u16 slot, u8 binop, u8 pad; pops one value
GET_LEN = _op("len", 0, 0)
HALT = _op("halt", 0, 0)

OP_NAME = [x[0] for x in OPCODES]
OP_SIZE = [1 + x[1] for x in OPCODES]
OP_POP = [x[2] for x in OPCODES]
OP_BY_NAME = {name: i for i, (name, _, _) in enumerate(OPCODES)}

BINOPS = {
    ADD: "+", SUB: "-", MUL: "*", DIV: "/", MOD: "%", POW: "**",
    EQ: "==", NE: "!=", LT: "<", LE: "<=", GT: ">", GE: ">=",
    AND: "and", OR: "or", BIT_AND: "&", BIT_OR: "|", BIT_XOR: "^",
    SHL: "<<", SHR: ">>",
}
# AUG_LOCAL encodes binary opcodes by their index in this table
AUG_OP_TABLE = [ADD, SUB, MUL, DIV, MOD, BIT_AND, BIT_OR, BIT_XOR, SHL, SHR]
AUG_OP_SYMBOL = {ADD: "+=", SUB: "-=", MUL: "*=", DIV: "/=", MOD: "%=",
                 BIT_AND: "&=", BIT_OR: "|=", BIT_XOR: "^=", SHL: "<<=", SHR: ">>="}

UNOPS = {NEG: "-", NOT: "not"}
JUMPS = {JMP, JMP_IF_FALSE, JMP_IF_TRUE, JMP_IF_FALSE_KEEP, JMP_IF_TRUE_KEEP}
CONST_PUSH = {PUSH_CONST, PUSH_TRUE, PUSH_FALSE, PUSH_NULL}
TERMINATORS = JUMPS | {RET, HALT}


class WaterError(Exception):
    pass


class WaterRuntimeError(WaterError):
    pass


@dataclass
class Instr:
    op: int
    arg: int = 0          # primary operand (const idx / slot / jump target)
    arg2: int = 0         # secondary operand (argc for CALL, binop for AUG_LOCAL)
    offset: int = 0       # byte offset in the function's code section

    @property
    def name(self) -> str:
        return OP_NAME[self.op]

    def __str__(self) -> str:
        extra = ""
        if self.op == CALL or self.op == TAIL_CALL:
            extra = f" {self.arg} {self.arg2}"
        elif self.op == AUG_LOCAL:
            extra = f" {self.arg} {OP_NAME[self.arg2] if self.arg2 < len(OP_NAME) else self.arg2}"
        elif OP_SIZE[self.op] > 1:
            extra = f" {self.arg}"
        return f"{self.name}{extra}"


@dataclass
class Function:
    name: str
    nparams: int
    nlocals: int
    code: list[Instr] = field(default_factory=list)
    local_names: list[str] = field(default_factory=list)


@dataclass
class Module:
    constants: list[Any] = field(default_factory=list)
    functions: list[Function] = field(default_factory=list)
    meta: dict[str, str] = field(default_factory=dict)
    has_symbols: bool = False

    def const_index(self, value: Any) -> int:
        # bool and int must not collide (True == 1 in Python)
        for i, c in enumerate(self.constants):
            if type(c) is type(value) and c == value:
                return i
        self.constants.append(value)
        return len(self.constants) - 1

    def const_str_index(self, value: str) -> int:
        for i, c in enumerate(self.constants):
            if isinstance(c, str) and c == value:
                return i
        self.constants.append(value)
        return len(self.constants) - 1

    def function_by_name(self, name: str) -> Function | None:
        for f in self.functions:
            if f.name == name:
                return f
        return None


# --- codec -----------------------------------------------------------------

_C_INT, _C_FLOAT, _C_STR, _C_BOOL, _C_NULL = 1, 2, 3, 4, 5


def encode_instr(ins: Instr) -> bytes:
    op = ins.op
    if not (0 <= op < len(OP_SIZE)):
        raise WaterError(f"invalid opcode {op}")
    size = OP_SIZE[op]
    if size == 1:
        return bytes([op])
    if size == 3:
        if not (0 <= ins.arg <= 0xFFFF):
            raise WaterError(f"operand out of range: {ins.arg}")
        return struct.pack("<BH", op, ins.arg)
    if size == 5:
        if not (0 <= ins.arg <= 0xFFFF and 0 <= ins.arg2 <= 0xFFFF):
            raise WaterError(f"operand out of range: {ins.arg}, {ins.arg2}")
        return struct.pack("<BHH", op, ins.arg, ins.arg2)
    raise WaterError("bad instruction size")


def decode_code(raw: bytes) -> list[Instr]:
    out: list[Instr] = []
    i = 0
    n = len(raw)
    while i < n:
        start = i
        op = raw[i]
        if op >= len(OP_SIZE):
            raise WaterError(f"illegal opcode 0x{op:02x} at byte {i}")
        size = OP_SIZE[op]
        if i + size > n:
            raise WaterError(f"truncated instruction at byte {i}")
        arg = arg2 = 0
        if size == 3:
            (arg,) = struct.unpack_from("<H", raw, i + 1)
        elif size == 5:
            arg, arg2 = struct.unpack_from("<HH", raw, i + 1)
        out.append(Instr(op, arg, arg2, start))
        i += size
    return out


def _pack_str(s: str) -> bytes:
    b = s.encode("utf-8")
    return struct.pack("<H", len(b)) + b


def _unpack_str(buf: bytes, pos: int) -> tuple[str, int]:
    (length,) = struct.unpack_from("<H", buf, pos)
    pos += 2
    return buf[pos:pos + length].decode("utf-8"), pos + length


def dumps(mod: Module) -> bytes:
    # Register function names in the constant pool before serializing CONST.
    name_idx = [mod.const_str_index(fn.name) for fn in mod.functions]
    cons = bytearray(struct.pack("<H", len(mod.constants)))
    for v in mod.constants:
        if v is None:
            cons.append(_C_NULL)
        elif isinstance(v, bool):
            cons.append(_C_BOOL)
            cons.append(1 if v else 0)
        elif isinstance(v, int):
            cons.append(_C_INT)
            cons += struct.pack("<q", v)
        elif isinstance(v, float):
            cons.append(_C_FLOAT)
            cons += struct.pack("<d", v)
        elif isinstance(v, str):
            cons.append(_C_STR)
            cons += _pack_str(v)
        else:
            raise WaterError(f"unsupported constant {v!r}")

    code = bytearray(struct.pack("<H", len(mod.functions)))
    for i, fn in enumerate(mod.functions):
        raw = b"".join(encode_instr(ins) for ins in fn.code)
        code += struct.pack("<HHHI", name_idx[i], fn.nparams, fn.nlocals, len(raw))
        code += raw

    syms = bytearray(struct.pack("<H", len(mod.functions)))
    for fn in mod.functions:
        names = fn.local_names[:fn.nlocals]
        names += [""] * (fn.nlocals - len(names))
        syms += struct.pack("<H", fn.nlocals)
        for name in names:
            syms += _pack_str(name)

    meta = bytearray(struct.pack("<H", len(mod.meta)))
    for k, v in mod.meta.items():
        meta += _pack_str(k) + _pack_str(v)

    sections = [(b"CONS", bytes(cons)), (b"CODE", bytes(code)),
                (b"SYMB", bytes(syms)), (b"META", bytes(meta))]
    flags = 1 if mod.has_symbols else 0
    out = bytearray(MAGIC + struct.pack("<HH", VERSION, flags))
    for tag, payload in sections:
        out += tag + struct.pack("<I", len(payload)) + payload
    return bytes(out)


def loads(data: bytes) -> Module:
    if len(data) < 16 or data[:8] != MAGIC:
        raise WaterError("not a Water bytecode (.wbc) file")
    version, flags = struct.unpack_from("<HH", data, 8)
    if version != VERSION:
        raise WaterError(f"unsupported WBC version {version}")
    pos = 12
    parts: dict[bytes, bytes] = {}
    while pos + 8 <= len(data):
        tag = data[pos:pos + 4]
        (length,) = struct.unpack_from("<I", data, pos + 4)
        pos += 8
        if pos + length > len(data):
            raise WaterError(f"truncated section {tag!r}")
        parts[tag] = data[pos:pos + length]
        pos += length

    mod = Module(has_symbols=bool(flags & 1))
    cons = parts.get(b"CONS", b"\0\0")
    (ncons,) = struct.unpack_from("<H", cons, 0)
    cp = 2
    for _ in range(ncons):
        t = cons[cp]
        cp += 1
        if t == _C_NULL:
            mod.constants.append(None)
        elif t == _C_BOOL:
            mod.constants.append(bool(cons[cp]))
            cp += 1
        elif t == _C_INT:
            (v,) = struct.unpack_from("<q", cons, cp)
            cp += 8
            mod.constants.append(v)
        elif t == _C_FLOAT:
            (v,) = struct.unpack_from("<d", cons, cp)
            cp += 8
            mod.constants.append(v)
        elif t == _C_STR:
            s, cp = _unpack_str(cons, cp)
            mod.constants.append(s)
        else:
            raise WaterError(f"bad constant tag {t}")

    code = parts.get(b"CODE", b"\0\0")
    (nfn,) = struct.unpack_from("<H", code, 0)
    cp = 2
    for _ in range(nfn):
        name_idx, nparams, nlocals, clen = struct.unpack_from("<HHHI", code, cp)
        cp += 10
        name = mod.constants[name_idx] if name_idx < len(mod.constants) else "?"
        fn = Function(str(name), nparams, nlocals, decode_code(code[cp:cp + clen]))
        cp += clen
        mod.functions.append(fn)

    sym = parts.get(b"SYMB", b"\0\0")
    if sym:
        (nsym,) = struct.unpack_from("<H", sym, 0)
        cp = 2
        for i in range(min(nsym, len(mod.functions))):
            (nlocals,) = struct.unpack_from("<H", sym, cp)
            cp += 2
            names = []
            for _ in range(nlocals):
                s, cp = _unpack_str(sym, cp)
                names.append(s)
            mod.functions[i].local_names = names

    meta = parts.get(b"META", b"\0\0")
    if meta:
        (nmeta,) = struct.unpack_from("<H", meta, 0)
        cp = 2
        for _ in range(nmeta):
            k, cp = _unpack_str(meta, cp)
            v, cp = _unpack_str(meta, cp)
            mod.meta[k] = v
    return mod


# --- disassembly -----------------------------------------------------------

def _cstr(v: Any) -> str:
    if isinstance(v, str):
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return repr(v)


def disassemble(mod: Module) -> str:
    lines = [f"; Water Bytecode v{VERSION} | {len(mod.functions)} functions | "
             f"{len(mod.constants)} constants | symbols={'yes' if mod.has_symbols else 'stripped'}"]
    for k, v in mod.meta.items():
        lines.append(f"; {k}: {v}")
    for fn in mod.functions:
        lines.append("")
        params = ", ".join(fn.local_names[:fn.nparams] or [f"p{i}" for i in range(fn.nparams)])
        lines.append(f"fn {fn.name}({params})  ; locals={fn.nlocals} params={fn.nparams}")
        for ins in fn.code:
            c = ""
            if ins.op == PUSH_CONST:
                c = f"  ; {_cstr(mod.constants[ins.arg]) if ins.arg < len(mod.constants) else '?'}"
            elif ins.op in (LOAD_GLOBAL, STORE_GLOBAL) or (ins.op in (CALL, TAIL_CALL)):
                idx = ins.arg
                c = f"  ; {_cstr(mod.constants[idx]) if idx < len(mod.constants) else '?'}"
            elif ins.op in (LOAD_LOCAL, STORE_LOCAL, INCR_LOCAL) and fn.local_names:
                names = fn.local_names
                c = f"  ; {names[ins.arg]}" if ins.arg < len(names) and names[ins.arg] else ""
            elif ins.op == AUG_LOCAL:
                c = f"  ; {AUG_OP_SYMBOL.get(ins.arg2, '?=')}"
            lines.append(f"  {ins.offset:04d}: {str(ins):<28s}{c}")
    return "\n".join(lines)
