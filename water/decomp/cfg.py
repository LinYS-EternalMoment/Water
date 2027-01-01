"""Control-flow graph, dominators, post-dominators and natural loops."""

from __future__ import annotations

from dataclasses import dataclass, field

from .. import bytecode as bc


@dataclass
class BasicBlock:
    id: int
    start: int                 # instruction index (inclusive)
    end: int                   # instruction index (exclusive)
    succs: list[int] = field(default_factory=list)     # block ids
    preds: list[int] = field(default_factory=list)
    term: str = "fallthrough"  # jmp | cond | ret | halt | fallthrough
    target: int | None = None      # jump target instruction index
    fallthrough: int | None = None # next instruction index if applicable
    branch_ins: bc.Instr | None = None

    @property
    def instructions(self) -> range:
        return range(self.start, self.end)


class CFG:
    def __init__(self, code: list[bc.Instr]):
        self.code = code
        self.blocks: list[BasicBlock] = []
        self.by_start: dict[int, int] = {}
        self._build()

    def _build(self) -> None:
        n = len(self.code)
        if n == 0:
            self.code = [bc.Instr(bc.PUSH_NULL), bc.Instr(bc.RET)]
            n = 2
        leaders = {0}
        for i, ins in enumerate(self.code):
            if ins.op in bc.JUMPS:
                if 0 <= ins.arg < n:
                    leaders.add(ins.arg)
                if i + 1 < n:
                    leaders.add(i + 1)
            elif ins.op in (bc.RET, bc.HALT):
                if i + 1 < n:
                    leaders.add(i + 1)
        ordered = sorted(leaders)
        for bid, start in enumerate(ordered):
            end = ordered[bid + 1] if bid + 1 < len(ordered) else n
            self.by_start[start] = bid
            last = self.code[end - 1]
            b = BasicBlock(bid, start, end)
            b.fallthrough = end if end < n else None
            if last.op == bc.JMP:
                b.term = "jmp"
                b.target = last.arg
                b.branch_ins = last
            elif last.op in bc.JUMPS:
                b.term = "cond"
                b.target = last.arg
                b.branch_ins = last
            elif last.op in (bc.RET, bc.HALT):
                b.term = "ret"
            else:
                b.term = "fallthrough"
            self.blocks.append(b)
        for b in self.blocks:
            if b.term == "jmp":
                if b.target in self.by_start:
                    b.succs = [self.by_start[b.target]]
            elif b.term == "cond":
                if b.fallthrough in self.by_start:
                    b.succs.append(self.by_start[b.fallthrough])
                if b.target in self.by_start:
                    b.succs.append(self.by_start[b.target])
            elif b.term == "fallthrough" and b.fallthrough in self.by_start:
                b.succs = [self.by_start[b.fallthrough]]
            for s in b.succs:
                self.blocks[s].preds.append(b.id)

    def block_at(self, ip: int) -> int:
        # largest leader <= ip
        lo, hi = 0, len(self.by_start) - 1
        starts = sorted(self.by_start)
        while lo <= hi:
            mid = (lo + hi) // 2
            if starts[mid] <= ip:
                lo = mid + 1
            else:
                hi = mid - 1
        return self.by_start[starts[max(0, hi)]]

    def reachable(self, start: int = 0) -> set[int]:
        seen = {start}
        stack = [start]
        while stack:
            b = stack.pop()
            for s in self.blocks[b].succs:
                if s not in seen:
                    seen.add(s)
                    stack.append(s)
        return seen

    def _dominators(self, reach: set[int], reverse: bool = False) -> tuple[dict[int, set[int]], dict[int, int | None]]:
        # reverse=False -> dominators; reverse=True -> post-dominators
        pred_or_succ = (lambda b: self.blocks[b].succs) if reverse else (lambda b: self.blocks[b].preds)
        if not reach:
            return {}, {}
        entries = {min(reach)}   # function entry is always the first reachable block
        if reverse:
            # virtual EXIT is implicit: exit blocks have no real post-dominators
            sets: dict[int, set[int]] = {b: {b} for b in reach}
        else:
            sets = {b: ({b} | entries) if b in entries else set(reach) for b in reach}
        changed = True
        while changed:
            changed = False
            for b in sorted(reach):
                if not reverse and b == min(reach):
                    continue   # entry's dominator set is always {entry}
                ps = [p for p in pred_or_succ(b) if p in reach]
                if not ps:
                    new = {b}
                else:
                    new = {b} | set.intersection(*(sets[p] for p in ps))
                if new != sets[b]:
                    sets[b] = new
                    changed = True
        immediate: dict[int, int | None] = {}
        for b in reach:
            cands = sets[b] - {b}
            immediate[b] = max(cands, key=lambda x: len(sets[x])) if cands else None
        return sets, immediate

    def dominators(self, reach: set[int] | None = None) -> tuple[dict[int, set[int]], dict[int, int | None]]:
        return self._dominators(reach if reach is not None else self.reachable(), reverse=False)

    def postdominators(self, reach: set[int] | None = None) -> tuple[dict[int, set[int]], dict[int, int | None]]:
        return self._dominators(reach if reach is not None else self.reachable(), reverse=True)

    def natural_loops(self, reach: set[int] | None = None) -> list[tuple[int, set[int], tuple[int, int]]]:
        """Return (header, body_block_ids, (tail, header)) for each natural loop."""
        reach = reach if reach is not None else self.reachable()
        dom, _ = self.dominators(reach)
        loops: list[tuple[int, set[int], tuple[int, int]]] = []
        for u in sorted(reach):
            for h in self.blocks[u].succs:
                if h in reach and h in dom.get(u, set()):
                    body = {h, u}
                    stack = [u]
                    while stack:
                        x = stack.pop()
                        for p in self.blocks[x].preds:
                            if p in reach and p not in body:
                                body.add(p)
                                stack.append(p)
                    loops.append((h, body, (u, h)))
        loops.sort(key=lambda x: len(x[1]))
        return loops

    def __repr__(self) -> str:
        return "\n".join(
            f"B{b.id}: [{b.start},{b.end}) {b.term} "
            f"target={b.target} succs={b.succs} preds={b.preds}"
            for b in self.blocks
        )
