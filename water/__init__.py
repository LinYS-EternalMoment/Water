"""Water — a multi-language compiler and the WT semantic decompilation engine.

    import water
    from water.frontend.compiler import compile_source
    from water.decomp import emit
    from water import vm

    mod = compile_source("fn add(a, b) { return a + b; }", "water")
    print(emit.Emitter("python").emit(mod))
"""

__version__ = "1.0.0"
__author__ = "BestMoment"

from . import bytecode, vm
from .frontend.compiler import compile_source
from .decomp import emit, traditional, wt

__all__ = ["__version__", "bytecode", "vm", "compile_source", "emit", "traditional", "wt"]
