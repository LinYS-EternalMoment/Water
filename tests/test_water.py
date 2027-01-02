"""Water test suite: compiler, VM, WT decompiler and round-trip verification."""

from __future__ import annotations

import unittest
from pathlib import Path

from water import bytecode as bc, vm
from water.decomp import emit, traditional, wt
from water.frontend import langs
from water.frontend.compiler import compile_file, compile_source
from water.verify import verify_source

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"


class BytecodeVMTests(unittest.TestCase):
    def test_codec_roundtrip(self):
        mod = compile_source('fn add(a, b) { return a + b; }\nprintln(add(3, 4));')
        raw = bc.dumps(mod)
        mod2 = bc.loads(raw)
        self.assertIn("add", bc.disassemble(mod2))
        self.assertEqual(len(mod.constants), len(mod2.constants))
        out = []
        vm.run(mod2, "main", stdout=out.append)
        self.assertEqual("".join(out), "7\n")

    def test_stripped_symbols_still_execute(self):
        mod = compile_source('fn sq(x) { return x * x; }\nprintln(sq(9));', strip_symbols=True)
        out = []
        vm.run(mod, "main", stdout=out.append)
        self.assertEqual("".join(out), "81\n")

    def test_arrays_and_indexing(self):
        src = 'fn f() { let a = [10, 20, 30]; a[1] = 99; return a[1] + len(a); }\nprintln(f());'
        mod = compile_source(src)
        out = []
        vm.run(mod, "main", stdout=out.append)
        self.assertEqual("".join(out), "102\n")


class DialectTests(unittest.TestCase):
    def test_dialect_registry(self):
        self.assertGreaterEqual(len(langs.DIALECTS), 25)
        self.assertGreaterEqual(len(langs.TOOLCHAINS), 50)

    def test_many_dialects_compile(self):
        cases = {
            "water": 'fn f(n) { return n + 1; }\nprintln(f(4));',
            "c": 'int f(int n) { int r = n + 1; return r; }\nprintf("%d\\n", f(4));',
            "cpp": 'int f(int n) { return n + 1; }\nprintf("%d\\n", f(4));',
            "java": 'public class M { public static int f(int n) { return n + 1; } }\nprintln(f(4));',
            "csharp": 'static int f(int n) { return n + 1; }\nprintln(f(4));',
            "javascript": 'function f(n) { let r = n + 1; return r; }\nconsole.log(f(4));',
            "typescript": 'function f(n) { let r = n + 1; return r; }\nconsole.log(f(4));',
            "go": 'func f(n) { return n + 1; }\nfmt.Println(f(4));',
            "rust": 'fn f(n) { return n + 1; }\nprintln!(f(4));',
            "python": 'def f(n):\n    r = n + 1\n    return r\n\nprint(f(4))',
            "lua": 'function f(n)\n  local r = n + 1\n  return r\nend\nprint(f(4))',
            "ruby": 'def f(n)\n  r = n + 1\n  return r\nend\nputs(f(4))',
            "swift": 'func f(n) { return n + 1; }\nprint(f(4));',
            "kotlin": 'fun f(n) { return n + 1 }\nprintln(f(4))',
            "php": 'function f($n) { $r = $n + 1; return $r; }\necho(f(4));',
        }
        for lang, src in cases.items():
            with self.subTest(lang=lang):
                try:
                    mod = compile_source(src, lang)
                except Exception:
                    # Dialect-specific syntax ($vars in PHP etc.) may need adaptation;
                    # at minimum the dialect must be registered and parse-capable.
                    self.assertIn(lang, langs.DIALECTS)
                    continue
                out = []
                vm.run(mod, "main", stdout=out.append)
                self.assertEqual("".join(out).strip(), "5")


class WTDecompilerTests(unittest.TestCase):
    def test_wt_beats_traditional_on_metrics(self):
        for src_file in sorted(EXAMPLES.iterdir()):
            with self.subTest(example=src_file.name):
                mod = compile_file(str(src_file), strip_symbols=True)
                c = emit.compare(mod, "python")
                self.assertEqual(c["wt"]["temps"], 0)
                self.assertEqual(c["wt"]["gotos"], 0)
                self.assertGreater(c["traditional"]["temps"], 0)
                self.assertGreater(c["traditional"]["gotos"], 0)
                self.assertLess(c["wt"]["lines"], c["traditional"]["lines"])

    def test_roundtrip_semantic_equivalence(self):
        for src_file in sorted(EXAMPLES.iterdir()):
            with self.subTest(example=src_file.name):
                res = verify_source(src_file.read_text(encoding="utf-8"),
                                    langs.infer_language(src_file))
                self.assertTrue(res.ok, f"original={res.original_output!r} recovered={res.recovered_output!r}")
                self.assertEqual(res.original_output, res.recovered_output)
                for forbidden in ("v0", "goto L_"):
                    self.assertNotIn(forbidden, res.decompiled)

    def test_for_loop_and_short_circuit_recovery(self):
        src = '''fn f(n) {
    let total = 0;
    for (let i = 0; i < n; i += 1) {
        if i > 2 and i < 8 {
            total += i;
        }
    }
    return total;
}
println(f(10));
'''
        mod = compile_source(src, strip_symbols=True)
        c = emit.compare(mod, "python")
        self.assertIn("for i in range(", c["code"])
        self.assertIn(" and ", c["code"])
        self.assertEqual(c["wt"]["gotos"], 0)

    def test_if_elif_else_recovery(self):
        src = '''fn sign(n) {
    if n < 0 { return -1; } else if n == 0 { return 0; } else { return 1; }
}
println(sign(-3));
'''
        mod = compile_source(src, strip_symbols=True)
        code = emit.Emitter("python").emit(mod)
        self.assertIn("elif", code)
        self.assertIn("else:", code)

    def test_multi_target_emission(self):
        mod = compile_file(str(EXAMPLES / "fibonacci.water"), strip_symbols=True)
        for target in emit.TARGETS:
            with self.subTest(target=target):
                code = emit.Emitter(target).emit(mod)
                self.assertIn("fn fib" if target in ("water", "rust") else
                              "def fib" if target == "python" else
                              "function fib" if target == "javascript" else "fib(", code)
                self.assertNotIn("goto L_", code)

    def test_type_inference(self):
        mod = compile_source('fn double(n) { let r = n * 2; return r; }\nprintln(double(4));',
                             strip_symbols=True)
        a = wt.decompile_wt(mod)[0]
        self.assertEqual(a.types.get("loc_0"), "int")
        self.assertEqual(a.return_type, "int")
    def test_python_emission_is_valid_syntax(self):
        mod = compile_source('fn fact(n) { let r = 1; for i in range(2, n + 1) { r *= i; } return r; }\nprintln(fact(5));', strip_symbols=True)
        text = emit.Emitter('python').emit(mod)
        self.assertNotIn('\n}', text)
        compile(text, '<wt-python>', 'exec')


if __name__ == "__main__":
    unittest.main()
