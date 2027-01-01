# WT Decompilation — Design Notes

## Why traditional decompilation is unreadable

A naive decompiler treats bytecode as a linear stream of stack operations.
Every `push` allocates a fresh temporary `vN`; every binary op consumes two and
produces another. Control flow is emitted as `goto` to byte-offset labels. For a
10-line loop this yields 40–80 lines of `v0 = 0; loc_1 = v0; ... goto L_0006;`,
with no type information, no loop structure and no dead-code elimination.

The fundamental mistake is **materialising the operand stack** instead of
**evaluating it symbolically**.

## WT's core representation

WBC instructions have fixed length and declared stack effects. WT exploits this
to lift stack values into expression DAGs:

```
E ::= Const(v) | Snapshot(name, slot) | Bin(op, E, E) | Un(op, E)
    | Call(name, [E]) | Index(E, E) | Array([E]) | Phi([(block, E)], slot)
```

The operand stack at each program point is a list of `E`, never a list of
temporary names.

### Snapshot invariance (sound copy propagation)

Let `S(k)` denote an immutable value equal to the contents of local slot `k`
*at its definition point*. Every `STORE_LOCAL k` emits a statement `k = e` and
sets the environment `env[k] = S(k)`. Existing environment entries are left
untouched: they still refer to the *old* `S(k)`, which remains valid because
`S(k)` is a value, not a mutable cell.

This solves the classic copy-propagation hazard:

```
t = a + b      # env[t] = a0 + b0
a = b          # env[a] = S(b); env[t] still a0 + b0
b = t          # must be b = a0 + b0, NOT b = a + b
```

Aliasing `env[k] = S(other)` (and skipping the copy statement) is permitted
only when `other`'s slot is never written — i.e. a parameter or read-only slot.
Otherwise the assignment is emitted, keeping semantics exact.

### Fixpoint stack & environment merging

For a block `B` with predecessors `P1…Pn`, WT joins the per-edge exit stacks
`stack_out[Pi -> B]` element-wise:

```
entry_stack[B][i] = simplify(Phi([(P1, s1[i]), ..., (Pn, sn[i])]))
```

and joins local environments:

```
env_in[B][k] = simplify(Phi([(P1, env1[k]), ..., (Pn, envn[k])], slot=k))
```

A `Phi(slot=k)` destructures back to the mutable variable `k` during AST
conversion — standard SSA destruction. Expression size is bounded (40 nodes)
at joins so the fixpoint always terminates.

### Short-circuit diamond folding

For `a and b`, Water emits:

```
  eval a
  JMP_IF_FALSE_KEEP L_merge   ; taken: keeps a; fallthrough: pops a
  eval b                      ; fallthrough block F
L_merge:                      ; stack: Phi([(jump, a), (F, b)])
```

WT records `keep_meta[bid] = ('and', a)` and reduces the merge-block stack Phi:

```
Phi([(bid, a), (F, b)])  ->  Bin('and', a, b)
```

The diamond is then collapsed for structural analysis: `bid` is treated as a
single fallthrough into `F` and on to `L_merge`, so the structurer sees a
linear sequence whose `STORE_LOCAL` consumes `a and b` — recovering the exact
original expression with zero temporaries and zero branches. `or` is symmetric
with `JMP_IF_TRUE_KEEP`.

### Loop trip-count / induction-variable recovery

A natural loop with header `h`, single preheader `p`, single latch `l` is
recognised as a `for` loop when:

1. `p` contains `v = start`;
2. `h`'s continuation condition is `v < bound` or `v <= bound`, with `bound`
   independent of `v`;
3. `l` increments `v` by a positive constant `step` (`INCR_LOCAL` or
   `AUG_LOCAL`);
4. `v` is not modified elsewhere in the loop body.

The loop is emitted as `for v in range(start, bound, step)` (with `bound + 1`
for `<=`), absorbing both the preheader initialisation and the latch increment.

### Structural analysis

Using dominators, immediate post-dominators (`ipdom`) and natural loops,
WT recursively structures regions:

* `loop header` → `structure_loop` (for/while);
* `conditional block` with `ipdom = M` → `If(cond, region(fall, {M}),
  region(jump, {M}))`, then continue at `M`;
* `conditional block` with both arms terminating → `If` with no continuation;
* otherwise linear fallthrough.

`goto` is emitted only when no structural reduction applies (irreducible CFG).

## Complexity

For typical functions, CFG/dominator/loop analysis is near-linear; the symbolic
fixpoint converges in ≤ 8 passes with bounded expression size. There is no
exponential path enumeration: joins are point-wise Phis, not path copies.

## Verification

`water verify` executes a reproducible accuracy check:

```
source -> compile --strip -> WBC -> WT decompile -> recompile -> execute both
                                                  compare stdout + return
```

Because symbols are stripped before decompilation, recovered names, loop
structure, expressions and types come purely from semantic analysis.
