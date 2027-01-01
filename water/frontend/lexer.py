"""Universal lexer for Water's dialect frontends."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator

from .langs import Dialect


class SyntaxErrorW(ValueError):
    def __init__(self, msg: str, line: int = 0):
        super().__init__(f"line {line}: {msg}" if line else msg)
        self.line = line


@dataclass
class Token:
    kind: str            # IDENT | NUMBER | STRING | OP | NEWLINE | INDENT | DEDENT | EOF
    value: str
    line: int
    col: int = 0

    def __repr__(self) -> str:
        return f"Token({self.kind}, {self.value!r}, L{self.line})"


MULTI_OPS = [
    "**", "==", "!=", "<=", ">=", "&&", "||", "<<", ">>",
    "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", ":=", "..", "=>", "->",
    "++", "--",
]
SINGLE_OPS = set("+-*/%=<>!&|^~(){}[],:;.?@")


def tokenize(src: str, dialect: Dialect) -> list[Token]:
    toks: list[Token] = []
    i, n, line, col = 0, len(src), 1, 0
    indents = [0]
    at_line_start = True
    pending_newline = False

    def emit(kind: str, value: str, ln: int, cl: int = 0) -> None:
        toks.append(Token(kind, value, ln, cl))

    while i < n:
        ch = src[i]
        was_line_start = at_line_start
        if ch == "\r":
            i += 1
            continue
        if ch == "\n":
            if dialect.block == "indent" and pending_newline:
                emit("NEWLINE", "", line)
            pending_newline = False
            line += 1
            col = 0
            i += 1
            at_line_start = True
            continue
        # indentation for indent-based dialects (must precede generic whitespace)
        if at_line_start and dialect.block == "indent":
            start = i
            width = 0
            while i < n and src[i] in " \t":
                width += 4 if src[i] == "\t" else 1
                i += 1
                col += 1
            if i >= n or src[i] == "\n" or src[i] == "#" or src.startswith("//", i):
                continue  # blank or comment-only line: indentation is irrelevant
            if pending_newline:
                emit("NEWLINE", "", line)
                pending_newline = False
            if width > indents[-1]:
                indents.append(width)
                emit("INDENT", "", line)
            elif width < indents[-1]:
                while len(indents) > 1 and width < indents[-1]:
                    indents.pop()
                    emit("DEDENT", "", line)
                if width != indents[-1]:
                    raise SyntaxErrorW("inconsistent indentation", line)
            at_line_start = False
            pending_newline = True
        else:
            at_line_start = False
            if dialect.block == "indent":
                pending_newline = True

        ch = src[i]  # refresh after indentation consumption

        if ch in " \t":
            i += 1
            col += 1
            continue

        # comments
        # '#' is a comment in scripting dialects and a preprocessor directive
        # at line start in C-family dialects; both are ignored by Water.
        if src.startswith("//", i) or ((dialect.hash_comment or was_line_start) and ch == "#") or \
           (dialect.dash_comment and src.startswith("--", i)):
            j = src.find("\n", i)
            i = n if j < 0 else j
            continue
        if src.startswith("/*", i):
            end = src.find("*/", i + 2)
            if end < 0:
                raise SyntaxErrorW("unterminated block comment", line)
            seg = src[i:end + 2]
            line += seg.count("\n")
            i = end + 2
            continue

        # strings
        if ch in "\"'`":
            quote = ch
            start_line = line
            i += 1
            col += 1
            buf = []
            while i < n and src[i] != quote:
                if src[i] == "\\" and i + 1 < n:
                    nxt = src[i + 1]
                    buf.append({"n": "\n", "t": "\t", "r": "\r"}.get(nxt, nxt))
                    i += 2
                    col += 2
                else:
                    buf.append(src[i])
                    i += 1
                    col += 1
            if i >= n:
                raise SyntaxErrorW("unterminated string literal", start_line)
            i += 1
            col += 1
            emit("STRING", "".join(buf), start_line, col)
            continue

        # numbers
        if ch.isdigit() or (ch == "." and i + 1 < n and src[i + 1].isdigit()):
            start_line, start_col = line, col
            j = i
            if src.startswith(("0x", "0X"), j):
                j += 2
                while j < n and src[j] in "0123456789abcdefABCDEF":
                    j += 1
            else:
                while j < n and (src[j].isdigit() or src[j] == "_"):
                    j += 1
                if j + 1 < n and src[j] == "." and src[j + 1].isdigit():
                    j += 1
                    while j < n and (src[j].isdigit() or src[j] == "_"):
                        j += 1
                if j < n and src[j] in "eE":
                    k = j + 1
                    if k < n and src[k] in "+-":
                        k += 1
                    if k < n and src[k].isdigit():
                        j = k
                        while j < n and src[j].isdigit():
                            j += 1
            emit("NUMBER", src[i:j].replace("_", ""), start_line, start_col)
            col += j - i
            i = j
            continue

        # identifiers
        if ch.isalpha() or ch == "_":
            j = i
            while j < n and (src[j].isalnum() or src[j] == "_"):
                j += 1
            emit("IDENT", src[i:j], line, col)
            col += j - i
            i = j
            continue

        # operators
        matched = None
        for op in MULTI_OPS:
            if src.startswith(op, i):
                matched = op
                break
        if matched:
            emit("OP", matched, line, col)
            i += len(matched)
            col += len(matched)
            continue
        if ch in SINGLE_OPS:
            emit("OP", ch, line, col)
            i += 1
            col += 1
            continue
        raise SyntaxErrorW(f"unexpected character {ch!r}", line)

    if dialect.block == "indent" and pending_newline:
        emit("NEWLINE", "", line)
    while len(indents) > 1:
        indents.pop()
        emit("DEDENT", "", line)
    emit("EOF", "", line)
    return toks
