"""Round-trip semantic verification of WT decompilation.

Compile source -> strip symbols -> WT decompile -> recompile recovered source
-> execute both on identical inputs -> compare stdout and return values.
This is a direct, reproducible measure of *accuracy* on stripped bytecode.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import bytecode as bc, vm
from .decomp import emit
from .frontend.compiler import compile_source


@dataclass
class VerificationResult:
    ok: bool
    original_output: str
    recovered_output: str
    original_return: object
    recovered_return: object
    target: str
    decompiled: str
    comparison: dict


def _execute(mod: bc.Module, args: list, entry: str = "main") -> tuple[str, object]:
    lines: list[str] = []
    ret = vm.run(mod, entry, args, stdout=lambda s: lines.append(s))
    return "".join(lines), ret


def verify_source(source: str, language: str = "water", target: str = "water",
                  args: list | None = None, entry: str = "main") -> VerificationResult:
    args = list(args or [])
    original = compile_source(source, language, strip_symbols=True)
    orig_out, orig_ret = _execute(original, args, entry)

    comp = emit.compare(original, target)
    decompiled = comp["code"]
    recovered_lang = "water" if target == "water" else target
    recovered = compile_source(decompiled, recovered_lang)
    rec_out, rec_ret = _execute(recovered, args, entry)

    ok = (orig_out == rec_out) and (orig_ret == rec_ret) and \
         (type(orig_ret) is type(rec_ret))
    return VerificationResult(ok, orig_out, rec_out, orig_ret, rec_ret,
                              target, decompiled, {
                                  "traditional": comp["traditional"],
                                  "wt": comp["wt"],
                                  "line_reduction_pct": comp["line_reduction_pct"],
                              })


def verify_module(mod: bc.Module, target: str = "water", args: list | None = None,
                  entry: str = "main") -> VerificationResult:
    args = list(args or [])
    orig_out, orig_ret = _execute(mod, args, entry)
    decompiled = emit.Emitter(target).emit(mod)
    recovered_lang = "water" if target == "water" else target
    recovered = compile_source(decompiled, recovered_lang)
    rec_out, rec_ret = _execute(recovered, args, entry)
    ok = (orig_out == rec_out) and (orig_ret == rec_ret) and (type(orig_ret) is type(rec_ret))
    return VerificationResult(ok, orig_out, rec_out, orig_ret, rec_ret,
                              target, decompiled, {"wt": emit.compare(mod, target)["wt"]})
