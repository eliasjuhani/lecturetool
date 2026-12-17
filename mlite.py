"""mlite: the part of MATLAB that lecture code uses, interpreted in Python with NumPy.

Lecture pages run it in the reader's browser (Pyodide), so a MATLAB example or task runs on the device the
page is open on (a laptop at school, a phone), with nothing installed and no MATLAB licence. It covers the
language (matrices, ranges, 1-based and logical indexing with `end`, if/for/while/switch/try, functions in the
script, anonymous functions, cells, structs), format short display, fprintf/sprintf, the common numeric,
string and linear-algebra functions, signal-processing basics (fft, filter, conv, freqz, fir1, windows) and
plotting through matplotlib. What it does not cover says so by name ("'butter' is not available here").

    run(code, tests) -> {"out", "images", "tests", "ran", "unsupported"}
"""
import base64
import io
import math
import re
import time

import numpy as np

TIME_LIMIT = 30.0          # seconds of running before a loop is taken to be endless
OUT_LIMIT = 200_000        # characters of output kept


class MError(Exception):
    """An error in the MATLAB code, worded the way MATLAB words it."""

    def __init__(self, msg, ident="", unsupported=False):
        super().__init__(msg)
        self.msg, self.ident, self.unsupported, self.line = msg, ident, unsupported, None


class _Return(Exception):
    pass


class _Break(Exception):
    pass


class _Continue(Exception):
    pass


# ---------------------------------------------------------------- values

class Char:
    """A character row vector ('text') or a string ("text")."""
    __slots__ = ("s", "dq")

    def __init__(self, s, dq=False):
        self.s, self.dq = str(s), dq


class Cell:
    __slots__ = ("a",)

    def __init__(self, a):
        self.a = a                     # a 2-D numpy object array

    @staticmethod
    def of(items, row=True):
        a = np.empty((1, len(items)) if row else (len(items), 1), dtype=object)
        for k, v in enumerate(items):
            a.flat[k] = v
        return Cell(a)


class Struct:
    __slots__ = ("f",)

    def __init__(self, f=None):
        self.f = dict(f or {})


class Func:
    """A function handle: @name, or @(x) expression with the variables it was made with."""
    __slots__ = ("name", "params", "body", "env", "text")

    def __init__(self, name=None, params=None, body=None, env=None, text=""):
        self.name, self.params, self.body, self.env, self.text = name, params, body, env, text


class CsList(list):
    """c{:}: several values where one was written."""


class Handle:
    """What gca / gcf / figure give back: enough for set(gca, ...) to be accepted."""
    __slots__ = ("kind",)

    def __init__(self, kind):
        self.kind = kind


COLON = object()                 # a bare ':' in an index


def mat(x):
    """Anything number-like as a 2-D array."""
    if isinstance(x, np.ndarray):
        if x.ndim == 2:
            return x
        if x.ndim == 0:
            return x.reshape(1, 1)
        if x.ndim == 1:
            return x.reshape(1, -1)
        raise MError("Arrays of more than two dimensions are not available here.", unsupported=True)
    if isinstance(x, Char):
        if not x.s:
            return np.zeros((0, 0))
        return np.array([[float(ord(c)) for c in x.s]])
    if isinstance(x, (bool, np.bool_)):
        return np.array([[bool(x)]])
    if isinstance(x, (int, float, np.integer, np.floating)):
        return np.array([[float(x)]])
    if isinstance(x, (complex, np.complexfloating)):
        return np.array([[complex(x)]])
    if isinstance(x, (list, tuple)):
        return mat(np.array(x, dtype=float))
    raise MError(f"Expected a numeric value, but got {cls(x)}.")


def num(x):
    """mat(), with logical turned into double: what arithmetic works on."""
    a = mat(x)
    if a.dtype == bool:
        return a.astype(float)
    if a.dtype.kind in "iu":
        return a.astype(float)
    return a


def tidy(a):
    """A complex result whose imaginary parts are all zero is real again, as in MATLAB."""
    if isinstance(a, np.ndarray) and a.dtype.kind == "c" and a.size and not np.any(a.imag):
        return a.real.copy()
    return a


def cls(v):
    if isinstance(v, Char):
        return "string" if v.dq else "char"
    if isinstance(v, Cell):
        return "cell"
    if isinstance(v, Struct):
        return "struct"
    if isinstance(v, Func):
        return "function_handle"
    if isinstance(v, np.ndarray) and v.dtype == bool:
        return "logical"
    return "double"


def scalar(v, what="value"):
    a = mat(v)
    if a.size != 1:
        raise MError(f"Expected a single number as the {what}.")
    x = a.flat[0]
    return x.real if isinstance(x, complex) or (hasattr(x, "imag") and x.imag == 0) else x


def intval(v, what="value"):
    x = float(np.real(scalar(v, what)))
    if x != round(x):
        raise MError(f"The {what} must be an integer.")
    return int(round(x))


def text(v):
    if isinstance(v, Char):
        return v.s
    if isinstance(v, Cell) and v.a.size == 1 and isinstance(v.a.flat[0], Char):
        return v.a.flat[0].s
    if isinstance(v, np.ndarray) and v.size and v.dtype.kind in "fiu" and np.all(v == np.round(v)) and v.min() >= 0:
        return "".join(chr(int(c)) for c in v.reshape(-1, order="F"))
    raise MError("Expected text (a char vector or string).")


def is_true(v):
    if isinstance(v, Char):
        return bool(v.s) and all(ord(c) for c in v.s)
    if isinstance(v, (Cell, Struct, Func)):
        raise MError(f"Conversion to logical from {cls(v)} is not possible.")
    a = mat(v)
    return a.size > 0 and bool(np.all(a != 0))


def is_empty(v):
    if isinstance(v, Char):
        return not v.s
    if isinstance(v, Cell):
        return v.a.size == 0
    if isinstance(v, (Struct, Func)):
        return False
    return mat(v).size == 0


def empty():
    return np.zeros((0, 0))


def logical(a):
    return np.asarray(a, dtype=bool)


# ---------------------------------------------------------------- tokens

KEYWORDS = {"if", "elseif", "else", "end", "for", "parfor", "while", "break", "continue", "function", "return",
            "switch", "case", "otherwise", "try", "catch", "global", "persistent",
            "endif", "endfor", "endwhile", "endfunction", "endswitch", "end_try_catch", "endparfor"}
END_ALIASES = {"endif", "endfor", "endwhile", "endfunction", "endswitch", "end_try_catch", "endparfor"}
# words written as commands: "hold on", "close all", "format long"
COMMANDS = {"hold", "grid", "close", "clear", "clc", "format", "axis", "figure", "clf", "more", "pkg", "warning",
            "box", "rng", "drawnow", "shg", "colormap", "legend", "diary", "echo", "clearvars", "disp"}
OPS = ["...", "==", "~=", "!=", "<=", ">=", "&&", "||", ".*", "./", ".\\", ".^", ".'",
       "+", "-", "*", "/", "\\", "^", "<", ">", "&", "|", "~", "!", "=", ":", ",", ";", "(", ")",
       "[", "]", "{", "}", "@", ".", "'"]
NUM_RE = re.compile(r"(\d+\.?\d*(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?)([ij](?![A-Za-z0-9_]))?")
ID_RE = re.compile(r"[A-Za-z_]\w*")


class Tok:
    __slots__ = ("kind", "val", "line", "ws")

    def __init__(self, kind, val, line, ws=False):
        self.kind, self.val, self.line, self.ws = kind, val, line, ws

    def __repr__(self):
        return f"{self.kind}:{self.val!r}"

    def isop(self, *vals):
        return self.kind == "OP" and self.val in vals

    def iskw(self, *vals):
        return self.kind == "KW" and self.val in vals


def lex(src):
    toks, i, n, line = [], 0, len(src), 1
    depth = []                             # open brackets: '(', '[', '{'
    ws = False

    def last():
        return toks[-1] if toks else None

    def value_end(t):
        return t is not None and (t.kind in ("NUM", "STR", "ID") or t.isop(")", "]", "}", "'", ".'")
                                  or (t.kind == "KW" and t.val == "end" and bool(depth)))

    def at_statement_start():
        t = last()
        return t is None or t.kind == "NL" or (not depth and t.isop(";", ",")) or \
            t.iskw("else", "try", "otherwise", "do")

    def emit(kind, val):
        nonlocal ws
        toks.append(Tok(kind, val, line, ws))
        ws = False

    while i < n:
        c = src[i]
        # comments: % or # to the end of the line; %{ ... %} on lines of their own
        if c in "%#":
            line_start = src.rfind("\n", 0, i) + 1
            if src[i + 1:i + 2] == "{" and not src[line_start:i].strip() and not src[i + 2:src.find("\n", i) if "\n" in src[i:] else n].strip():
                close = re.compile(r"^[ \t]*[%#]\}[ \t]*$", re.M).search(src, i)
                end = close.end() if close else n
                line += src.count("\n", i, end)
                i = end
                continue
            while i < n and src[i] != "\n":
                i += 1
            continue
        if src.startswith("...", i):                  # continued on the next line
            while i < n and src[i] != "\n":
                i += 1
            i += 1
            line += 1
            ws = True
            continue
        if c == "\n":
            if depth and depth[-1] in "[{":
                if toks and not last().isop(";", "[", "{", ","):
                    emit("OP", ";")
            elif not depth:
                emit("NL", "\n")
            line += 1
            i += 1
            continue
        if c in " \t\r":
            j = i
            while j < n and src[j] in " \t\r":
                j += 1
            if depth and depth[-1] in "[{" and value_end(last()) and j < n:
                nxt, after = src[j], src[j + 1:j + 2]
                starts = nxt.isalnum() or nxt in "_([{@'\"" or (nxt == "." and after.isdigit())
                if nxt in "+-" and after not in " \t\r\n=" and after:
                    starts = True
                if nxt in "~!" and after not in "=":
                    starts = True
                if starts:
                    emit("OP", ",")
            ws = True
            i = j
            continue
        # a quote: a transpose straight after a value, otherwise the start of text
        if c == "'" and value_end(last()) and not (ws and depth and depth[-1] in "[{"):
            emit("OP", "'")
            i += 1
            continue
        if c in "'\"":
            j, buf = i + 1, []
            while True:
                if j >= n or src[j] == "\n":
                    raise MError("A quoted text is not closed on its line." if c == "'" else
                                 "A double-quoted string is not closed on its line.")
                if src[j] == c:
                    if src[j + 1:j + 2] == c:
                        buf.append(c)
                        j += 2
                        continue
                    break
                buf.append(src[j])
                j += 1
            emit("STR", ("".join(buf), c == '"'))
            i = j + 1
            continue
        if c.isdigit() or (c == "." and src[i + 1:i + 2].isdigit()):
            m = NUM_RE.match(src, i)
            t = m.group(1)
            if t.endswith(".") and src[m.end(1):m.end(1) + 1] in ("*", "/", "\\", "^", "'"):
                t = t[:-1]                        # 2.*x is 2 .* x
                end = i + len(t)
                emit("NUM", float(t))
                i = end
                continue
            v = float(t)
            emit("NUM", complex(0, v) if m.group(2) else v)
            i = m.end()
            continue
        if c.isalpha() or c == "_":
            m = ID_RE.match(src, i)
            word = m.group(0)
            j = m.end()
            if word in KEYWORDS:
                emit("KW", "end" if word in END_ALIASES else word)
                i = j
                continue
            if word in COMMANDS and at_statement_start():
                rest = src[j:src.find("\n", j) if "\n" in src[j:] else n]
                cm = re.match(r"[ \t]+((?:'(?:[^']|'')*'|[^\s=(;,%#\"'])(?:'(?:[^']|'')*'|[^;,\n%#'])*)", rest)
                if cm and not re.match(r"[ \t]*[=(]", rest) and not re.match(r"[ \t]+[-+*/^<>&|=~]=?[ \t]", rest):
                    words = [quoted.replace("''", "'") if q else bare
                             for q, quoted, bare in re.findall(r"(')((?:[^']|'')*)'|(\S+)", cm.group(1))]
                    emit("CMD", (word, words))
                    i = j + cm.end()
                    continue
            emit("ID", word)
            i = j
            continue
        for op in OPS:
            if src.startswith(op, i):
                break
        else:
            raise MError(f"Invalid character '{c}' in the code.")
        if op in "([{":
            depth.append(op)
        elif op in ")]}":
            if depth:
                depth.pop()
        emit("OP", {"!": "~", "!=": "~="}.get(op, op))
        i += len(op)
    emit("EOF", None)
    return toks


# ---------------------------------------------------------------- parser
# expressions are tuples: (kind, ...); statements are tuples ending in their line number

class Parser:
    def __init__(self, src):
        self.src = src
        self.toks = lex(src)
        self.p = 0
        self.index_depth = 0
        self.funcs = {}

    def peek(self, k=0):
        return self.toks[min(self.p + k, len(self.toks) - 1)]

    def next(self):
        t = self.toks[self.p]
        self.p += 1
        return t

    def expect_op(self, val):
        t = self.next()
        if not t.isop(val):
            raise self.err(f"Expected '{val}' here, found {self.show(t)}.", t)
        return t

    def show(self, t):
        return "the end of the code" if t.kind == "EOF" else "the end of the line" if t.kind == "NL" else f"'{t.val if t.kind != 'STR' else t.val[0]}'"

    def err(self, msg, t=None):
        e = MError(msg)
        e.line = (t or self.peek()).line
        return e

    # ---- statements
    def program(self):
        body = self.block(())
        if self.peek().kind != "EOF":
            t = self.peek()
            raise self.err(f"Unexpected {self.show(t)}: an 'end' without a block to close?", t)
        return body

    def skip_seps(self):
        while self.peek().kind == "NL" or self.peek().isop(";", ","):
            self.next()

    def block(self, terms):
        out = []
        while True:
            self.skip_seps()
            t = self.peek()
            if t.kind == "EOF" or (t.kind == "KW" and t.val in terms):
                return out
            if t.iskw("function"):
                self.function()
                continue
            if t.kind == "KW" and t.val in ("end", "else", "elseif", "case", "otherwise", "catch"):
                raise self.err(f"'{t.val}' here does not close anything.", t)
            out.append(self.statement())

    def end_of_statement(self):
        """True when the statement shows its result (it did not end in ';')."""
        t = self.peek()
        if t.isop(";"):
            self.next()
            return False
        if t.isop(",") or t.kind == "NL":
            self.next()
            return True
        if t.kind == "EOF" or t.kind == "KW":
            return True
        raise self.err(f"Unexpected {self.show(t)}: is an operator or a comma missing?", t)

    def statement(self):
        t = self.peek()
        line = t.line
        if t.kind == "CMD":
            self.next()
            self.end_of_statement()
            return ("cmd", t.val[0], t.val[1], line)
        if t.kind == "KW":
            k = t.val
            if k == "if":
                return self.if_()
            if k in ("for", "parfor"):
                return self.for_()
            if k == "while":
                self.next()
                cond = self.expr()
                body = self.block(("end",))
                self.close(t)
                return ("while", cond, body, line)
            if k == "switch":
                return self.switch()
            if k == "try":
                return self.try_()
            if k in ("break", "continue", "return"):
                self.next()
                self.end_of_statement()
                return (k, line)
            if k in ("global", "persistent"):
                self.next()
                names = []
                while self.peek().kind == "ID":
                    names.append(self.next().val)
                self.end_of_statement()
                return (k, names, line)
        # [a, b] = f(...)
        if t.isop("["):
            targets = self.try_targets()
            if targets is not None:
                rhs = self.expr()
                show = self.end_of_statement()
                return ("massign", targets, rhs, show, line)
        e = self.expr()
        if self.peek().isop("="):
            self.next()
            lv = self.lvalue(e)
            rhs = self.expr()
            show = self.end_of_statement()
            return ("assign", lv, rhs, show, line)
        show = self.end_of_statement()
        return ("expr", e, show, line)

    def close(self, opener):
        t = self.peek()
        if not t.iskw("end"):
            raise self.err(f"The '{opener.val}' on line {opener.line} has no 'end'.", t)
        self.next()

    def if_(self):
        t = self.next()
        clauses = [(self.expr(), self.block(("elseif", "else", "end")))]
        other = []
        while True:
            k = self.peek()
            if k.iskw("elseif"):
                self.next()
                clauses.append((self.expr(), self.block(("elseif", "else", "end"))))
            elif k.iskw("else"):
                self.next()
                other = self.block(("end",))
            else:
                break
        self.close(t)
        return ("if", clauses, other, t.line)

    def for_(self):
        t = self.next()
        paren = self.peek().isop("(") and self.peek(1).kind == "ID" and self.peek(2).isop("=")
        if paren:
            self.next()
        var = self.next()
        if var.kind != "ID":
            raise self.err("A for loop needs a variable: for k = 1:10", var)
        self.expect_op("=")
        rng = self.expr()
        if paren:
            self.expect_op(")")
        body = self.block(("end",))
        self.close(t)
        return ("for", var.val, rng, body, t.line)

    def switch(self):
        t = self.next()
        subject = self.expr()
        cases, other = [], []
        self.skip_seps()
        while self.peek().iskw("case"):
            self.next()
            v = self.expr()
            cases.append((v, self.block(("case", "otherwise", "end"))))
        if self.peek().iskw("otherwise"):
            self.next()
            other = self.block(("end",))
        self.close(t)
        return ("switch", subject, cases, other, t.line)

    def try_(self):
        t = self.next()
        body = self.block(("catch", "end"))
        ident, handler = None, []
        if self.peek().iskw("catch"):
            c = self.next()
            if self.peek().kind == "ID" and self.peek().line == c.line and \
                    (self.peek(1).kind in ("NL", "EOF") or self.peek(1).isop(";")):
                ident = self.next().val
            handler = self.block(("end",))
        self.close(t)
        return ("try", body, ident, handler, t.line)

    def function(self):
        t = self.next()
        outs = []
        if self.peek().isop("["):
            self.next()
            while not self.peek().isop("]"):
                tok = self.next()
                if tok.kind == "ID":
                    outs.append(tok.val)
                elif not tok.isop(","):
                    raise self.err("Write the outputs as [a, b] = name(...)", tok)
            self.next()
            self.expect_op("=")
            name = self.next().val
        else:
            first = self.next()
            if self.peek().isop("="):
                self.next()
                outs = [first.val]
                name = self.next().val
            else:
                name = first.val
        params = []
        if self.peek().isop("("):
            self.next()
            while not self.peek().isop(")"):
                tok = self.next()
                if tok.kind == "ID":
                    params.append(tok.val)
                elif tok.isop("~"):
                    params.append("~")
                elif not tok.isop(","):
                    raise self.err("Write the inputs as name(a, b)", tok)
            self.next()
        body = self.block(("end", "function"))
        if self.peek().iskw("end"):
            self.next()
        self.funcs[name] = {"name": name, "params": params, "outs": outs, "body": body, "line": t.line}

    def try_targets(self):
        """[a, ~, s.f] = ... : the targets, or None when the bracket is a matrix after all."""
        depth, k = 0, self.p
        while True:
            t = self.toks[k]
            if t.kind in ("EOF", "NL"):
                return None
            if t.isop("[", "(", "{"):
                depth += 1
            elif t.isop("]", ")", "}"):
                depth -= 1
                if depth == 0:
                    break
            k += 1
        if not (self.toks[k + 1].isop("=") and not self.toks[k + 1].isop("==")):
            return None
        self.next()                                         # [
        targets = []
        while not self.peek().isop("]"):
            if self.peek().isop(","):
                self.next()
                continue
            if self.peek().isop("~") and (self.peek(1).isop(",", "]")):
                self.next()
                targets.append(None)
                continue
            targets.append(self.lvalue(self.postfix()))
        self.next()                                         # ]
        self.expect_op("=")
        return targets

    def lvalue(self, e):
        chain = []
        while True:
            k = e[0]
            if k == "id":
                chain.reverse()
                return (e[1], chain)
            if k == "index":
                chain.append((e[3], e[2]))
                e = e[1]
            elif k == "field":
                chain.append((".", e[2]))
                e = e[1]
            elif k == "dynfield":
                chain.append((".()", e[2]))
                e = e[1]
            else:
                raise self.err("Only a variable, or a part of one, can be assigned to.")

    # ---- expressions, lowest precedence first
    def expr(self):
        return self.oror()

    def oror(self):
        a = self.andand()
        while self.peek().isop("||"):
            self.next()
            a = ("oror", a, self.andand())
        return a

    def andand(self):
        a = self.elor()
        while self.peek().isop("&&"):
            self.next()
            a = ("andand", a, self.elor())
        return a

    def elor(self):
        a = self.eland()
        while self.peek().isop("|"):
            self.next()
            a = ("bin", "|", a, self.eland())
        return a

    def eland(self):
        a = self.compare()
        while self.peek().isop("&"):
            self.next()
            a = ("bin", "&", a, self.compare())
        return a

    def compare(self):
        a = self.range_()
        while self.peek().isop("==", "~=", "<", "<=", ">", ">="):
            op = self.next().val
            a = ("bin", op, a, self.range_())
        return a

    def range_(self):
        if self.index_depth and self.peek().isop(":") and (self.peek(1).isop(",", ")", "}")):
            self.next()
            return ("colon",)
        a = self.additive()
        if self.peek().isop(":") and not (self.peek(1).isop(",", ")", "}", "]") or self.peek(1).kind in ("NL", "EOF")):
            self.next()
            b = self.additive()
            if self.peek().isop(":"):
                self.next()
                c = self.additive()
                return ("range", a, b, c)
            return ("range", a, None, b)
        return a

    def additive(self):
        a = self.multiplicative()
        while self.peek().isop("+", "-"):
            op = self.next().val
            a = ("bin", op, a, self.multiplicative())
        return a

    def multiplicative(self):
        a = self.unary()
        while self.peek().isop("*", "/", "\\", ".*", "./", ".\\"):
            op = self.next().val
            a = ("bin", op, a, self.unary())
        return a

    def unary(self):
        if self.peek().isop("-", "+", "~"):
            op = self.next().val
            return ("un", op, self.unary())
        return self.power()

    def power(self):
        a = self.postfix()
        while self.peek().isop("^", ".^"):
            op = self.next().val
            if self.peek().isop("-", "+", "~"):
                u = self.next().val
                b = ("un", u, self.postfix())
            else:
                b = self.postfix()
            a = ("bin", op, a, b)
        return a

    def postfix(self):
        e = self.primary()
        while True:
            t = self.peek()
            if t.isop("(") and not (t.ws and self.in_matrix()):
                self.next()
                e = ("index", e, self.args(")"), "()")
            elif t.isop("{") and not (t.ws and self.in_matrix()):
                self.next()
                e = ("index", e, self.args("}"), "{}")
            elif t.isop(".") and self.peek(1).kind in ("ID", "KW") and not t.ws:
                self.next()
                e = ("field", e, self.next().val)
            elif t.isop(".") and self.peek(1).isop("("):
                self.next()
                self.next()
                f = self.expr()
                self.expect_op(")")
                e = ("dynfield", e, f)
            elif t.isop("'", ".'"):
                self.next()
                e = ("post", t.val, e)
            else:
                return e

    _matrix_depth = 0

    def in_matrix(self):
        return self._matrix_depth > 0

    def args(self, closer):
        out = []
        self.index_depth += 1
        saved, self._matrix_depth = self._matrix_depth, 0
        try:
            if self.peek().isop(closer):
                self.next()
                return out
            while True:
                if self.peek().isop(":") and self.peek(1).isop(",", closer):
                    self.next()
                    out.append(("colon",))
                else:
                    out.append(self.expr())
                t = self.next()
                if t.isop(closer):
                    return out
                if not t.isop(","):
                    raise self.err(f"Expected ',' or '{closer}' here, found {self.show(t)}.", t)
        finally:
            self.index_depth -= 1
            self._matrix_depth = saved

    def primary(self):
        t = self.next()
        if t.kind == "NUM":
            return ("num", t.val)
        if t.kind == "STR":
            return ("str", t.val[0], t.val[1])
        if t.kind == "ID":
            return ("id", t.val)
        if t.iskw("end") and self.index_depth:
            return ("end",)
        if t.isop("("):
            saved, self._matrix_depth = self._matrix_depth, 0
            e = self.expr()
            self._matrix_depth = saved
            self.expect_op(")")
            return ("paren", e)
        if t.isop("["):
            return ("matrix", self.rows("]"))
        if t.isop("{"):
            return ("cell", self.rows("}"))
        if t.isop("@"):
            if self.peek().isop("("):
                start = self.peek()
                self.next()
                params = []
                while not self.peek().isop(")"):
                    p = self.next()
                    if p.kind == "ID":
                        params.append(p.val)
                    elif p.isop("~"):
                        params.append("~")
                    elif not p.isop(","):
                        raise self.err("Write an anonymous function as @(x) expression", p)
                self.next()
                saved, self._matrix_depth = self._matrix_depth, 0
                body_start = self.p
                body = self.expr()
                self._matrix_depth = saved
                src = self.source_text(body_start, self.p)
                return ("anon", params, body, "@(" + ",".join(params) + ")" + src)
            name = self.next()
            if name.kind != "ID":
                raise self.err("Write a function handle as @name or @(x) expression", name)
            return ("fhandle", name.val)
        if t.isop(":") and self.index_depth:
            return ("colon",)
        raise self.err(f"Unexpected {self.show(t)} in an expression.", t)

    def source_text(self, a, b):
        parts = []
        for t in self.toks[a:b]:
            v = t.val
            if t.kind == "STR":
                v = ('"' + v[0] + '"') if v[1] else ("'" + v[0].replace("'", "''") + "'")
            elif t.kind == "NUM":
                v = (fmt_g(v.imag) + "i") if isinstance(v, complex) else fmt_g(v)
            parts.append(str(v))
        return "".join(parts)

    def rows(self, closer):
        self._matrix_depth += 1
        saved_index, self.index_depth = self.index_depth, self.index_depth
        rows, row = [], []
        try:
            while True:
                t = self.peek()
                if t.isop(closer):
                    self.next()
                    if row:
                        rows.append(row)
                    return rows
                if t.isop(";"):
                    self.next()
                    if row:
                        rows.append(row)
                    row = []
                    continue
                if t.isop(","):
                    self.next()
                    continue
                if t.kind in ("EOF",):
                    raise self.err(f"A '{'[' if closer == ']' else '{'}' is not closed.", t)
                if t.kind == "NL":
                    self.next()
                    continue
                row.append(self.expr())
        finally:
            self._matrix_depth -= 1
            self.index_depth = saved_index


def fmt_g(x):
    if float(x).is_integer():
        return str(int(x))
    return repr(float(x))


# ---------------------------------------------------------------- indexing

def to_pos(k, n, which=None, grow=False):
    """0-based positions from a MATLAB index (numbers or a logical mask) into n elements."""
    if k is COLON:
        return np.arange(n)
    if isinstance(k, Char):
        k = mat(k)
    if isinstance(k, (Cell, Struct, Func)):
        raise MError("Array indices must be positive integers or logical values.")
    a = mat(k)
    if a.dtype == bool:
        flat = a.reshape(-1, order="F")
        pos = np.nonzero(flat)[0]
        if not grow and pos.size and pos[-1] >= n:
            raise MError(f"The logical index is longer than the array ({n} elements).")
        return pos
    flat = np.real(a.reshape(-1, order="F")) if a.dtype.kind == "c" else a.reshape(-1, order="F")
    if flat.size and (np.any(flat != np.round(flat)) or np.any(flat < 1)):
        bad = flat[(flat != np.round(flat)) | (flat < 1)][0]
        raise MError(f"Array indices must be positive integers or logical values (got {fmt_g(bad) if np.isfinite(bad) else bad}).")
    pos = flat.astype(np.int64) - 1
    if not grow and pos.size and pos.max() >= n:
        where = "" if which is None else f" in position {which}"
        raise MError(f"Index exceeds the array bounds{where}: index {pos.max() + 1}, but there are only {n}.")
    return pos


def is_mask(k):
    return isinstance(k, np.ndarray) and k.dtype == bool


def subsref(A, idx):
    """A(idx) for a 2-D numpy array (numbers, logicals or objects)."""
    if not idx:
        return A
    if len(idx) == 1:
        k = idx[0]
        flat = A.reshape(-1, order="F")
        if k is COLON:
            return flat.reshape(-1, 1)
        pos = to_pos(k, flat.size)
        res = flat[pos]
        kk = mat(k) if not isinstance(k, np.ndarray) else k
        row_src = A.shape[0] == 1 and A.shape[1] != 1
        col_src = A.shape[1] == 1 and A.shape[0] != 1
        if is_mask(k):
            shape = (1, res.size) if (A.shape[0] == 1 and A.ndim == 2 and not col_src) else (res.size, 1)
            if A.shape[0] == 1 and kk.shape[0] == 1:
                shape = (1, res.size)
        elif (row_src or col_src) and (kk.shape[0] == 1 or kk.shape[1] == 1):
            shape = (1, res.size) if row_src else (res.size, 1)
        else:
            shape = kk.shape
        return res.reshape(shape, order="F")
    extra = idx[2:]
    for k in extra:
        if k is not COLON and not np.all(to_pos(k, 1) == 0):
            raise MError("Index exceeds the array bounds: arrays here have two dimensions.")
    r = to_pos(idx[0], A.shape[0], 1)
    c = to_pos(idx[1], A.shape[1], 2)
    return A[np.ix_(r, c)]


def grown(A, rows, cols, fill):
    if rows <= A.shape[0] and cols <= A.shape[1]:
        return A.copy()
    B = np.empty((max(rows, A.shape[0]), max(cols, A.shape[1])), dtype=A.dtype)
    B[...] = fill
    B[:A.shape[0], :A.shape[1]] = A
    return B


def subsasgn(A, idx, B, fill=0.0):
    """A(idx) = B, growing A as needed. A and B are 2-D arrays of a common dtype."""
    if len(idx) == 1:
        k = idx[0]
        if k is COLON:
            if B.size == 1:
                out = np.empty_like(A)
                out[...] = B.flat[0]
                return out
            if B.size != A.size:
                raise MError(f"Unable to perform assignment: the left side has {A.size} elements and the right side {B.size}.")
            return B.reshape(A.shape, order="F").astype(A.dtype)
        pos = to_pos(k, A.size, grow=True)
        need = int(pos.max()) + 1 if pos.size else 0
        if need > A.size:
            if A.size == 0:
                A = grown(np.zeros((1, 0), dtype=A.dtype) if A.dtype != object else np.empty((1, 0), dtype=object), 1, need, fill)
            elif A.shape[0] == 1:
                A = grown(A, 1, need, fill)
            elif A.shape[1] == 1:
                A = grown(A, need, 1, fill)
            else:
                raise MError("Attempt to grow an array along an ambiguous dimension: use two indices, A(r, c).")
        else:
            A = A.copy()
        flat = A.reshape(-1, order="F")
        if B.size == 1:
            if A.dtype == object:                       # one value (maybe an array) into each cell
                for p in pos:
                    flat[p] = B.flat[0]
            else:
                flat[pos] = B.flat[0]
        elif B.size == pos.size:
            if A.dtype == object:
                for p, v in zip(pos, B.reshape(-1, order="F")):
                    flat[p] = v
            else:
                flat[pos] = B.reshape(-1, order="F")
        else:
            raise MError(f"Unable to perform assignment: {pos.size} elements on the left, {B.size} on the right.")
        return flat.reshape(A.shape, order="F")
    if len(idx) > 2:
        for k in idx[2:]:
            if k is not COLON and not np.all(to_pos(k, 1, grow=True) == 0):
                raise MError("Arrays here have two dimensions.", unsupported=True)
        idx = idx[:2]
    rk, ck = idx
    if rk is COLON:
        r = np.arange(A.shape[0] if A.size or A.shape[0] else (B.shape[0] if B.size != 1 else 1))
        if A.shape[0] == 0 and B.size != 1:
            r = np.arange(B.shape[0])
    else:
        r = to_pos(rk, A.shape[0], grow=True)
    if ck is COLON:
        c = np.arange(A.shape[1] if A.shape[1] else (B.shape[1] if B.size != 1 else 1))
    else:
        c = to_pos(ck, A.shape[1], grow=True)
    need_r = int(r.max()) + 1 if r.size else 0
    need_c = int(c.max()) + 1 if c.size else 0
    A = grown(A, need_r, need_c, fill)
    target = (r.size, c.size)
    if A.dtype == object:
        src = B.reshape(target, order="F") if B.size == r.size * c.size and B.size != 1 else None
        if B.size != 1 and src is None:
            raise MError(f"Unable to perform assignment: the left side is {target[0]}x{target[1]}, the right side {B.shape[0]}x{B.shape[1]}.")
        for i, rr in enumerate(r):
            for j, cc in enumerate(c):
                A[rr, cc] = B.flat[0] if src is None else src[i, j]
        return A
    if B.size == 1:
        A[np.ix_(r, c)] = B.flat[0]
    elif B.size == r.size * c.size:
        if B.shape != target and not (min(B.shape) == 1 and min(target) == 1):
            raise MError(f"Unable to perform assignment: the left side is {target[0]}x{target[1]}, the right side {B.shape[0]}x{B.shape[1]}.")
        A[np.ix_(r, c)] = B.reshape(target, order="F")
    else:
        raise MError(f"Unable to perform assignment: the left side is {target[0]}x{target[1]}, the right side {B.shape[0]}x{B.shape[1]}.")
    return A


def delete_at(A, idx):
    """A(idx) = []"""
    if len(idx) == 1:
        k = idx[0]
        if k is COLON:
            return np.zeros((0, 0), dtype=A.dtype)
        pos = to_pos(k, A.size)
        keep = np.ones(A.size, dtype=bool)
        keep[pos] = False
        rest = A.reshape(-1, order="F")[keep]
        return rest.reshape(-1, 1) if (A.shape[1] == 1 and A.shape[0] != 1) else rest.reshape(1, -1)
    rk, ck = idx[:2]
    if rk is COLON or (is_full(rk, A.shape[0])):
        keep = np.ones(A.shape[1], dtype=bool)
        keep[to_pos(ck, A.shape[1])] = False
        return A[:, keep]
    if ck is COLON or is_full(ck, A.shape[1]):
        keep = np.ones(A.shape[0], dtype=bool)
        keep[to_pos(rk, A.shape[0])] = False
        return A[keep, :]
    raise MError("A null assignment can have only one non-colon index.")


def is_full(k, n):
    if k is COLON:
        return True
    pos = to_pos(k, n)
    return set(pos.tolist()) == set(range(n))


def common(A, B):
    """A and B as arrays of one dtype, for assigning B into A."""
    if A.dtype == object or B.dtype == object:
        return A.astype(object), B.astype(object)
    if A.dtype.kind == "c" or B.dtype.kind == "c":
        return A.astype(complex), B.astype(complex)
    if A.dtype == bool and B.dtype == bool:
        return A, B
    return A.astype(float), B.astype(float)


# ---------------------------------------------------------------- arithmetic

ELEMENTWISE = {"+", "-", ".*", "./", ".\\", ".^", "==", "~=", "<", "<=", ">", ">=", "&", "|"}
OPNAME = {"+": "plus", "-": "minus", "*": "mtimes", "/": "mrdivide", "\\": "mldivide", "^": "mpower",
          ".*": "times", "./": "rdivide", ".\\": "ldivide", ".^": "power", "==": "eq", "~=": "ne", "<": "lt",
          "<=": "le", ">": "gt", ">=": "ge", "&": "and", "|": "or"}


def check_sizes(A, B):
    for x, y in zip(A.shape, B.shape):
        if x != y and x != 1 and y != 1:
            raise MError(f"Arrays have incompatible sizes for this operation ({A.shape[0]}x{A.shape[1]} and "
                         f"{B.shape[0]}x{B.shape[1]}).")


def binop(op, a, b):
    for v in (a, b):
        if isinstance(v, (Cell, Struct, Func)):
            raise MError(f"Operator '{op}' is not supported for operands of type '{cls(v)}'.")
    if op in ("==", "~=") and isinstance(a, Char) and isinstance(b, Char) and (a.dq or b.dq):
        eq = a.s == b.s
        return np.array([[eq if op == "==" else not eq]])
    if op == "+" and isinstance(a, Char) and isinstance(b, Char) and (a.dq or b.dq):
        return Char(a.s + b.s, True)
    A, B = mat(a), mat(b)
    if op in ("&", "|"):
        check_sizes(A, B)
        return (A != 0) & (B != 0) if op == "&" else (A != 0) | (B != 0)
    if op in ("==", "~=", "<", "<=", ">", ">="):
        check_sizes(A, B)
        if op in ("==", "~="):
            r = A == B if op == "==" else A != B
        else:
            x, y = np.real(A), np.real(B)
            r = {"<": x < y, "<=": x <= y, ">": x > y, ">=": x >= y}[op]
        return np.asarray(r, dtype=bool)
    A, B = num(A), num(B)
    if op in ("+", "-", ".*", "./", ".\\"):
        check_sizes(A, B)
        r = {"+": lambda: A + B, "-": lambda: A - B, ".*": lambda: A * B,
             "./": lambda: A / B, ".\\": lambda: B / A}[op]()
        return tidy(r)
    if op == ".^":
        check_sizes(A, B)
        return power(A, B)
    if op == "*":
        if A.size == 1 or B.size == 1:
            return tidy(A * B)
        if A.shape[1] != B.shape[0]:
            raise MError(f"Incorrect dimensions for matrix multiplication ({A.shape[0]}x{A.shape[1]} * "
                         f"{B.shape[0]}x{B.shape[1]}): the columns of the first must match the rows of the second. "
                         "For elementwise multiplication, use '.*'.")
        return tidy(A @ B)
    if op == "/":
        if B.size == 1:
            return tidy(A / B)
        return tidy(mldivide(B.T, A.T).T)
    if op == "\\":
        if A.size == 1:
            return tidy(B / A)
        return tidy(mldivide(A, B))
    if op == "^":
        if A.size == 1 and B.size == 1:
            return power(A, B)
        if B.size == 1 and A.shape[0] == A.shape[1]:
            p = float(np.real(B.flat[0]))
            if p == int(p):
                if p < 0:
                    return tidy(np.linalg.matrix_power(np.linalg.inv(A), int(-p)))
                return tidy(np.linalg.matrix_power(A, int(p)))
        raise MError("For '^' the matrix must be square and the power a scalar: for elementwise power, use '.^'.")
    raise MError(f"Operator '{op}' is not available here.", unsupported=True)


def power(A, B):
    if A.dtype.kind != "c" and B.dtype.kind != "c" and np.any((A < 0) & (B != np.round(B))):
        A = A.astype(complex)
    return tidy(np.power(A, B))


def mldivide(A, B):
    if A.shape[0] != B.shape[0]:
        raise MError(f"Matrix dimensions must agree for '\\\\' ({A.shape[0]}x{A.shape[1]} and {B.shape[0]}x{B.shape[1]}).")
    if A.shape[0] == A.shape[1]:
        try:
            if np.linalg.cond(A) < 1e15:
                return np.linalg.solve(A, B)
        except np.linalg.LinAlgError:
            pass
    return np.linalg.lstsq(A, B, rcond=None)[0]


def concat(rows):
    """[a, b; c, d]"""
    out_rows = []
    kind = "num"
    flat = [v for row in rows for v in row]
    if any(isinstance(v, Cell) for v in flat):
        kind = "cell"
    elif any(isinstance(v, Char) for v in flat):
        kind = "char"
    elif any(isinstance(v, Struct) for v in flat):
        kind = "struct"
    if kind == "struct":
        items = [v for v in flat if not is_empty(v)]
        if len(items) == 1:
            return items[0]
        raise MError("Arrays of structs are not available here: use a cell array of structs.", unsupported=True)
    if kind == "char" and any(isinstance(v, Char) and v.dq for v in flat):
        if len(flat) == 1:
            return flat[0]
        return Cell(np.array([[v if isinstance(v, Char) else Char(fmt_g(scalar(v))) for v in row] for row in rows],
                             dtype=object)) if len(rows) > 1 else Cell.of([v for v in rows[0]])
    for row in rows:
        parts = []
        for v in row:
            if kind == "cell":
                a = v.a if isinstance(v, Cell) else np.array([[v]], dtype=object)
            elif isinstance(v, Func):
                raise MError("Function handles cannot be put in a matrix: use a cell array {@f, @g}.")
            else:
                a = mat(v)
            if a.size == 0 and not (a.shape[0] and kind == "num"):
                continue
            parts.append(a)
        if not parts:
            continue
        h = parts[0].shape[0]
        for a in parts:
            if a.shape[0] != h:
                raise MError("Dimensions of arrays being concatenated are not consistent (a row has parts of different heights).")
        out_rows.append(np.hstack(parts) if len(parts) > 1 else parts[0])
    if not out_rows:
        if kind == "char":
            return Char("")
        return Cell(np.empty((0, 0), dtype=object)) if kind == "cell" else empty()
    w = out_rows[0].shape[1]
    for a in out_rows:
        if a.shape[1] != w:
            raise MError("Dimensions of arrays being concatenated are not consistent (rows of different lengths).")
    if kind == "cell":
        return Cell(np.vstack(out_rows) if len(out_rows) > 1 else out_rows[0])
    dt = [a.dtype for a in out_rows]
    res = np.vstack(out_rows) if len(out_rows) > 1 else out_rows[0]
    if kind == "char":
        if res.shape[0] != 1:
            raise MError("Several lines of text in one char array are not available here: use a cell array {'a'; 'b'}.",
                         unsupported=True)
        return Char("".join(chr(int(c)) for c in np.real(res).reshape(-1)))
    if all(d == bool for d in dt):
        return res.astype(bool)
    return tidy(res)


def colon_range(a, step, b):
    a, b = float(np.real(scalar(a))), float(np.real(scalar(b)))
    s = 1.0 if step is None else float(np.real(scalar(step)))
    if s == 0 or (s > 0 and a > b) or (s < 0 and a < b) or any(map(math.isnan, (a, s, b))):
        return np.zeros((1, 0))
    n = int(math.floor((b - a) / s + 1e-10)) + 1
    if n > 50_000_000:
        raise MError("That range has too many elements.")
    return (a + s * np.arange(n, dtype=float)).reshape(1, -1)


# ---------------------------------------------------------------- display (format short)

def fmt_scalar(x, long=False):
    if isinstance(x, (bool, np.bool_)):
        return str(int(x))
    if isinstance(x, (complex, np.complexfloating)):
        re_, im = fmt_scalar(x.real, long), fmt_scalar(abs(x.imag), long)
        return f"{re_} {'-' if x.imag < 0 else '+'} {im}i"
    x = float(x)
    if math.isnan(x):
        return "NaN"
    if math.isinf(x):
        return "Inf" if x > 0 else "-Inf"
    if x == int(x) and abs(x) < 1e10:
        return str(int(x))
    ax = abs(x)
    if long:
        return f"{x:.15f}" if 1e-4 <= ax < 1e5 else f"{x:.15e}"
    return f"{x:.4f}" if 1e-4 <= ax < 1e5 else f"{x:.4e}"


def fmt_matrix(A, long=False):
    if A.dtype == bool:
        cells = [[str(int(v)) for v in row] for row in A]
    elif A.dtype.kind == "c":
        cells = [[fmt_scalar(complex(v), long) for v in row] for row in A]
    else:
        real = A[np.isfinite(A)]
        ints = real.size == 0 or (np.all(real == np.round(real)) and np.max(np.abs(real)) < 1e10)
        if ints:
            cells = [[fmt_scalar(v) for v in row] for row in A]
        else:
            big = np.max(np.abs(real)) if real.size else 0
            small = np.min(np.abs(real[real != 0])) if np.any(real != 0) else 1
            sci = big >= 1e5 or small < 1e-4
            d = 15 if long else 4
            cells = [[("NaN" if math.isnan(v) else ("Inf" if v > 0 else "-Inf") if math.isinf(v)
                       else (f"{v:.{d}e}" if sci else f"{v:.{d}f}")) for v in row] for row in A]
    w = max(len(c) for row in cells for c in row) + 3
    return "\n".join("".join(c.rjust(w) for c in row) for row in cells)


def show_value(v, long=False):
    """What disp(v) prints."""
    if isinstance(v, Char):
        return v.s
    if isinstance(v, Cell):
        return show_cell(v)
    if isinstance(v, Struct):
        return show_struct(v)
    if isinstance(v, Func):
        return v.text or ("@" + (v.name or ""))
    if isinstance(v, Handle):
        return f"  {v.kind}"
    A = mat(v)
    if A.size == 0:
        return ""
    if A.size == 1:
        return fmt_scalar(A.flat[0], long)
    return fmt_matrix(A, long)


def brief(v):
    if isinstance(v, Char):
        return f'"{v.s}"' if v.dq else f"'{v.s}'"
    if isinstance(v, Cell):
        return f"{v.a.shape[0]}×{v.a.shape[1]} cell"
    if isinstance(v, Struct):
        return "[1×1 struct]"
    if isinstance(v, Func):
        return v.text or "@" + (v.name or "")
    A = mat(v)
    if A.size == 1:
        return fmt_scalar(A.flat[0])
    if A.size == 0:
        return "[]"
    if A.size <= 10 and min(A.shape) == 1:
        return "[" + " ".join(fmt_scalar(x) for x in A.reshape(-1)) + "]"
    return f"[{A.shape[0]}×{A.shape[1]} {cls(v)}]"


def show_cell(c):
    a = c.a
    if a.size == 0:
        return "  {}"
    lines = [f"  {a.shape[0]}×{a.shape[1]} cell array", ""]
    for row in a:
        lines.append("    " + "    ".join(("{" + brief(v) + "}") if not isinstance(v, Cell) else "{" + brief(v) + "}" for v in row))
    return "\n".join(lines)


def show_struct(s):
    if not s.f:
        return "  struct with no fields."
    w = max(len(k) for k in s.f)
    return "\n".join(["  struct with fields:", ""] + [f"    {k.rjust(w)}: {brief(v)}" for k, v in s.f.items()])


def display(name, v, long=False):
    if isinstance(v, Char):
        return f"{name} =\n\n    0×0 empty char array\n" if not v.s and not v.dq else \
            f"{name} = " + (f'"{v.s}"' if v.dq else f"'{v.s}'") + "\n"
    if isinstance(v, (Cell, Struct)):
        return f"{name} =\n\n{show_value(v)}\n\n"
    if isinstance(v, Func):
        return f"{name} =\n\n  function_handle with value:\n\n    {show_value(v)}\n\n"
    if isinstance(v, Handle):
        return f"{name} =\n\n  {v.kind}\n\n"
    A = mat(v)
    if A.size == 0:
        return f"{name} =\n\n     []\n\n"
    if A.size == 1:
        return f"{name} = {fmt_scalar(A.flat[0], long)}\n"
    return f"{name} =\n\n{fmt_matrix(A, long)}\n\n"


# ---------------------------------------------------------------- the interpreter

class Interp:
    def __init__(self):
        self.out = []
        self.out_len = 0
        self.funcs = {}
        self.ws = {}
        self.globals = {}
        self.persist = {}
        self.end_ctx = []
        self.depth = 0
        self.line = 0
        self.long = False
        self.started = time.time()
        self.ticks = 0
        self.tic = time.time()
        self.cur_ws = self.ws
        self.plot = Plotter(self)

    # ---- output
    def write(self, s):
        if self.out_len > OUT_LIMIT:
            return
        self.out.append(s)
        self.out_len += len(s)
        if self.out_len > OUT_LIMIT:
            self.out.append("\n… (output cut off)\n")

    def output(self):
        return "".join(self.out)

    # ---- running
    def run(self, src):
        p = Parser(src)
        prog = p.program()
        self.funcs.update(p.funcs)
        self.started = time.time()
        with np.errstate(all="ignore"):
            try:
                self.block(prog, self.ws)
            except _Return:
                pass
            except (_Break, _Continue):
                pass

    def block(self, stmts, ws):
        for s in stmts:
            self.ticks += 1
            if self.ticks % 500 == 0 and time.time() - self.started > TIME_LIMIT:
                raise MError(f"Stopped after {int(TIME_LIMIT)} seconds: is there a loop that never ends?")
            self.line = s[-1]
            self.cur_ws = ws
            try:
                self.stmt(s, ws)
            except MError as e:
                if e.line is None:
                    e.line = s[-1]
                raise
            except (_Return, _Break, _Continue):
                raise
            except RecursionError:
                raise MError("Maximum recursion depth reached.")
            except (ValueError, TypeError, IndexError, ZeroDivisionError, OverflowError, np.linalg.LinAlgError,
                    AttributeError, KeyError) as e:
                err = MError(f"{type(e).__name__}: {e}")
                err.line = s[-1]
                raise err

    def stmt(self, s, ws):
        k = s[0]
        if k == "expr":
            e, show = s[1], s[2]
            if e[0] == "id" and e[1] in ws:
                if show:
                    self.write(display(e[1], ws[e[1]], self.long))
                return
            vals = self.multi(e, ws, 0)
            if vals:
                v = vals[0]
                if v is None:
                    return
                ws["ans"] = v
                if show:
                    self.write(display("ans", v, self.long))
        elif k == "assign":
            (name, chain), rhs, show = s[1], s[2], s[3]
            if chain and chain[-1][0] == "()" and rhs == ("matrix", []):
                self.assign(name, chain, None, ws, delete=True)
            else:
                v = self.value(rhs, ws)
                if isinstance(v, CsList):
                    if len(v) != 1:
                        raise MError("Assign several values with [a, b] = c{:}.")
                    v = v[0]
                self.assign(name, chain, v, ws)
            if show:
                self.write(display(name, ws[name], self.long))
        elif k == "massign":
            targets, rhs, show = s[1], s[2], s[3]
            vals = self.multi(rhs, ws, len(targets))
            if len(vals) < len([t for t in targets if t is not None]) and len(vals) < len(targets):
                raise MError("Too many output arguments.")
            for t, v in zip(targets, vals):
                if t is None:
                    continue
                self.assign(t[0], t[1], v, ws)
                if show:
                    self.write(display(t[0], ws[t[0]], self.long))
        elif k == "if":
            for cond, body in s[1]:
                if is_true(self.value(cond, ws)):
                    self.block(body, ws)
                    return
            self.block(s[2], ws)
        elif k == "for":
            var, rng, body = s[1], s[2], s[3]
            v = self.value(rng, ws)
            if isinstance(v, Cell):
                cols = [Cell(v.a[:, j:j + 1]) for j in range(v.a.shape[1])]
            elif isinstance(v, Char):
                cols = [Char(c) for c in v.s]
            elif isinstance(v, Struct):
                cols = [v]
            else:
                A = mat(v)
                cols = [A[:, j:j + 1] for j in range(A.shape[1])] if A.size else []
            for c in cols:
                ws[var] = c
                try:
                    self.block(body, ws)
                except _Break:
                    break
                except _Continue:
                    continue
        elif k == "while":
            while is_true(self.value(s[1], ws)):
                try:
                    self.block(s[2], ws)
                except _Break:
                    break
                except _Continue:
                    continue
        elif k == "switch":
            subject = self.value(s[1], ws)
            for case, body in s[2]:
                cv = self.value(case, ws)
                options = list(cv.a.reshape(-1)) if isinstance(cv, Cell) else [cv]
                if any(self.matches(subject, o) for o in options):
                    self.block(body, ws)
                    return
            self.block(s[3], ws)
        elif k == "try":
            try:
                self.block(s[1], ws)
            except MError as e:
                if s[2]:
                    ws[s[2]] = Struct({"message": Char(e.msg), "identifier": Char(e.ident), "stack": Struct()})
                self.block(s[3], ws)
        elif k == "break":
            raise _Break()
        elif k == "continue":
            raise _Continue()
        elif k == "return":
            raise _Return()
        elif k == "global":
            for n in s[1]:
                if n not in self.globals:
                    self.globals[n] = ws.get(n, empty())
                ws[n] = self.globals[n]
        elif k == "persistent":
            pass
        elif k == "cmd":
            self.command(s[1], s[2], ws)

    def matches(self, subject, option):
        if isinstance(subject, Char) or isinstance(option, Char):
            return isinstance(subject, Char) and isinstance(option, Char) and subject.s == option.s
        a, b = mat(subject), mat(option)
        return a.size == 1 and b.size == 1 and a.flat[0] == b.flat[0]

    def command(self, name, args, ws):
        if name == "disp":
            self.write(" ".join(args) + "\n")
            return
        if name in ("clear", "clearvars"):
            names = [a for a in args if not a.startswith("-")]
            if not names or "all" in names:
                ws.clear()
                if "all" in names:
                    self.plot.close_all()
            else:
                for n in names:
                    ws.pop(n, None)
            return
        if name == "format":
            self.long = bool(args) and args[0].lower() == "long"
            return
        if name in ("clc", "more", "pkg", "drawnow", "shg", "diary", "echo", "box"):
            return
        if name == "warning":
            return
        if name == "rng":
            self.call("rng", [Char(a) if not re.fullmatch(r"\d+", a) else mat(float(a)) for a in args], 0)
            return
        self.call(name, [Char(a) for a in args], 0)

    # ---- assignment
    def assign(self, name, chain, v, ws, delete=False):
        if isinstance(v, Func) and v.name is None and v.body is None:
            pass
        cur = ws.get(name)
        ws[name] = self.assign_into(cur, chain, v, delete, ws)
        if name in self.globals:
            self.globals[name] = ws[name]

    def index_args(self, cur, args, ws):
        out = []
        for k, a in enumerate(args):
            if a == ("colon",):
                out.append(COLON)
                continue
            self.end_ctx.append((cur, k, len(args)))
            try:
                v = self.value(a, ws)
            finally:
                self.end_ctx.pop()
            if isinstance(v, CsList):
                out.extend(v)
            else:
                out.append(v)
        return out

    def assign_into(self, cur, chain, v, delete, ws):
        if not chain:
            return v
        kind, arg = chain[0]
        rest = chain[1:]
        if kind in (".", ".()"):
            field = arg if kind == "." else text(self.value(arg, ws))
            if cur is None or (not isinstance(cur, Struct) and is_empty(cur)):
                cur = Struct()
            if not isinstance(cur, Struct):
                raise MError(f"Unable to set field '{field}': the variable is a {cls(cur)}, not a struct.")
            new = Struct(cur.f)
            new.f[field] = self.assign_into(cur.f.get(field), rest, v, delete, ws)
            return new
        idx = self.index_args(cur if cur is not None else empty(), arg, ws)
        if kind == "{}":
            if cur is None or (not isinstance(cur, Cell) and is_empty(cur)):
                cur = Cell(np.empty((0, 0), dtype=object))
            if not isinstance(cur, Cell):
                raise MError(f"Brace indexing is for cell arrays; this variable is a {cls(cur)}.")
            if rest:
                inner = subsref(cur.a, idx) if cur.a.size else np.empty((0, 0), dtype=object)
                el = inner.flat[0] if inner.size == 1 else None
                v = self.assign_into(el, rest, v, delete, ws)
            A = cur.a
            B = np.empty((1, 1), dtype=object)
            B[0, 0] = v
            return Cell(fill_cells(subsasgn(A, idx, B, fill=None)))
        # ()
        if rest:
            if isinstance(cur, Struct) and all(i is not COLON and np.all(mat(i) == 1) for i in idx):
                return self.assign_into(cur, rest, v, delete, ws)
            if isinstance(cur, Cell) and rest[0][0] == "{}":
                raise MError("Write c{i}{j} or c{i}(j) rather than c(i){j}.")
            raise MError("Arrays of structs are not available here: use a cell array of structs.", unsupported=True)
        if delete:
            if cur is None:
                return empty()
            if isinstance(cur, Cell):
                return Cell(delete_at(cur.a, idx))
            if isinstance(cur, Char):
                codes = delete_at(mat(cur), idx) if cur.s else empty()
                return Char("".join(chr(int(c)) for c in codes.reshape(-1)))
            return delete_at(mat(cur), idx)
        if isinstance(cur, Cell) or (cur is None and isinstance(v, Cell)):
            A = cur.a if isinstance(cur, Cell) else np.empty((0, 0), dtype=object)
            if isinstance(v, Cell):
                B = v.a
            else:
                B = np.empty((1, 1), dtype=object)
                B[0, 0] = v
            return Cell(fill_cells(subsasgn(A, idx, B, fill=None)))
        if isinstance(cur, Struct):
            raise MError("Arrays of structs are not available here: use a cell array of structs.", unsupported=True)
        if isinstance(v, (Cell, Struct, Func)):
            if cur is None or is_empty(cur):
                if all(i is not COLON and np.all(mat(i) == 1) for i in idx):
                    return v
            raise MError(f"Conversion to double from {cls(v)} is not possible.")
        as_char = isinstance(cur, Char) and (isinstance(v, Char) or True)
        A = mat(cur) if cur is not None else empty()
        if A.size == 0 and isinstance(cur, Char):
            A = np.zeros((0, 0))
        B = mat(v)
        A2, B2 = common(A, B)
        res = subsasgn(A2, idx, B2, fill=0.0 if A2.dtype != bool else False)
        if as_char:
            return Char("".join(chr(int(c)) if c else "\0" for c in np.real(res).reshape(-1, order="F")))
        return tidy(res)

    # ---- expressions
    def value(self, e, ws):
        """One value of an expression."""
        vals = self.multi(e, ws, 1)
        if not vals:
            raise MError("This call gives no value to use here.")
        if isinstance(e, tuple) and e[0] == "index" and e[3] == "{}" and len(vals) > 1:
            return CsList(vals)
        return vals[0]

    def multi(self, e, ws, nargout):
        """The values of an expression: several for a call with [a, b] = ..., or for c{:}."""
        k = e[0]
        if k == "num":
            v = e[1]
            return [np.array([[v]], dtype=complex if isinstance(v, complex) else float)]
        if k == "str":
            return [Char(e[1], e[2])]
        if k == "id":
            name = e[1]
            if name in ws:
                return [ws[name]]
            return self.as_list(self.call(name, [], max(nargout, 1) if nargout else 0, ws=ws))
        if k == "paren":
            v = self.value(e[1], ws)
            return [v[0] if isinstance(v, CsList) and len(v) == 1 else v]
        if k == "end":
            if not self.end_ctx:
                raise MError("'end' can be used only inside an index.")
            cur, pos, n = self.end_ctx[-1]
            if isinstance(cur, Cell):
                shape = cur.a.shape
            elif isinstance(cur, (Struct, Func)):
                shape = (1, 1)
            else:
                shape = mat(cur).shape
            size = int(np.prod(shape)) if n == 1 else (shape[pos] if pos < 2 else 1)
            return [np.array([[float(size)]])]
        if k == "colon":
            return [COLON]
        if k == "range":
            return [colon_range(self.value(e[1], ws), None if e[2] is None else self.value(e[2], ws), self.value(e[3], ws))]
        if k == "bin":
            return [binop(e[1], self.value(e[2], ws), self.value(e[3], ws))]
        if k == "un":
            v = self.value(e[2], ws)
            if isinstance(v, (Cell, Struct, Func)):
                raise MError(f"Operator '{e[1]}' is not supported for operands of type '{cls(v)}'.")
            if e[1] == "~":
                return [mat(v) == 0]
            a = num(v)
            return [-a if e[1] == "-" else a]
        if k == "post":
            v = self.value(e[2], ws)
            if isinstance(v, Cell):
                return [Cell(v.a.T)]
            if isinstance(v, Char):
                return [mat(v).T]
            a = mat(v)
            return [a.conj().T if e[1] == "'" and a.dtype.kind == "c" else a.T]
        if k == "oror":
            return [np.array([[is_true(self.value(e[1], ws)) or is_true(self.value(e[2], ws))]])]
        if k == "andand":
            return [np.array([[is_true(self.value(e[1], ws)) and is_true(self.value(e[2], ws))]])]
        if k == "matrix":
            return [concat([[x for el in row for x in self.spread(el, ws)] for row in e[1]])]
        if k == "cell":
            rows = []
            for row in e[1]:
                items = []
                for el in row:
                    v = self.value(el, ws)
                    if isinstance(v, CsList):
                        items.extend(Cell.of([x]) for x in v)
                    elif isinstance(v, Cell):
                        items.append(Cell.of([v]) if not (el[0] == "cell") else Cell.of([v]))
                    else:
                        items.append(Cell.of([v]))
                rows.append(items)
            return [concat(rows) if rows else Cell(np.empty((0, 0), dtype=object))]
        if k == "anon":
            return [Func(params=e[1], body=e[2], env=dict(ws), text=e[3])]
        if k == "fhandle":
            return [Func(name=e[1], text="@" + e[1])]
        if k == "field":
            base = self.value(e[1], ws)
            return [self.get_field(base, e[2])]
        if k == "dynfield":
            base = self.value(e[1], ws)
            return [self.get_field(base, text(self.value(e[2], ws)))]
        if k == "index":
            return self.index(e, ws, nargout)
        raise MError(f"Cannot evaluate '{k}'.")

    def spread(self, el, ws):
        v = self.value(el, ws)
        return list(v) if isinstance(v, CsList) else [v]

    @staticmethod
    def as_list(r):
        if r is None:
            return [None]
        if isinstance(r, tuple):
            return list(r)
        return [r]

    def get_field(self, base, name):
        if isinstance(base, Struct):
            if name not in base.f:
                raise MError(f"Unrecognized field name \"{name}\".")
            return base.f[name]
        if isinstance(base, Handle):
            return empty()
        raise MError(f"Dot indexing is not supported for variables of type '{cls(base)}'.")

    def index(self, e, ws, nargout):
        base, args, kind = e[1], e[2], e[3]
        if base[0] == "id" and base[1] not in ws:
            if kind == "{}":
                raise MError(f"Unrecognized function or variable '{base[1]}'.")
            vals = self.call_args(args, ws)
            return self.as_list(self.call(base[1], vals, nargout, ws=ws))
        cur = self.value(base, ws)
        if isinstance(cur, Func) and kind == "()":
            return self.as_list(self.call_func(cur, self.call_args(args, ws), nargout))
        idx = self.index_args(cur, args, ws)
        if kind == "{}":
            if not isinstance(cur, Cell):
                raise MError(f"Brace indexing is not supported for variables of type '{cls(cur)}'.")
            sub = subsref(cur.a, idx)
            items = list(sub.reshape(-1, order="F"))
            return items if items else []
        if isinstance(cur, Cell):
            return [Cell(subsref(cur.a, idx))]
        if isinstance(cur, Char):
            codes = subsref(mat(cur) if cur.s else np.zeros((0, 0)), idx)
            return [Char("".join(chr(int(c)) for c in np.real(codes).reshape(-1, order="F")), cur.dq)]
        if isinstance(cur, Struct):
            if all(i is not COLON and np.all(mat(i) == 1) for i in idx) or all(i is COLON for i in idx):
                return [cur]
            raise MError("Index exceeds the number of array elements: a struct here holds one element.")
        if isinstance(cur, Handle):
            return [cur]
        return [subsref(mat(cur), idx)]

    def call_args(self, args, ws):
        out = []
        for a in args:
            if a == ("colon",):
                out.append(Char(":"))
                continue
            v = self.value(a, ws)
            if isinstance(v, CsList):
                out.extend(v)
            else:
                out.append(v)
        return out

    # ---- calls
    def call(self, name, args, nargout, ws=None):
        if name in self.funcs:
            return self.call_user(self.funcs[name], args, nargout)
        fn = BUILTINS.get(name)
        if fn is not None:
            return fn(self, args, nargout)
        if name in UNSUPPORTED:
            raise MError(f"'{name}' is not available in the browser's MATLAB (it covers the core language and the "
                         f"common functions). {UNSUPPORTED[name]}".strip(), unsupported=True)
        raise MError(f"Unrecognized function or variable '{name}'.")

    def call_func(self, f, args, nargout):
        if f.body is None:
            return self.call(f.name, args, nargout)
        if len(args) > len(f.params) and "varargin" not in f.params:
            raise MError("Too many input arguments.")
        local = dict(f.env)
        for p, v in zip(f.params, args):
            if p == "varargin":
                local[p] = Cell.of(args[f.params.index("varargin"):])
                break
            if p != "~":
                local[p] = v
        self.depth += 1
        if self.depth > 256:
            raise MError("Maximum recursion depth reached.")
        try:
            vals = self.multi(f.body, local, nargout)
        finally:
            self.depth -= 1
        if nargout > 1:
            return tuple(vals)
        return vals[0] if vals else None

    def call_user(self, fdef, args, nargout):
        params, outs = fdef["params"], fdef["outs"]
        if len(args) > len(params) and not (params and params[-1] == "varargin"):
            raise MError(f"Too many input arguments for {fdef['name']} (it takes {len(params)}).")
        local = {}
        for k, p in enumerate(params):
            if p == "varargin" and k == len(params) - 1:
                local[p] = Cell.of(args[k:])
                break
            if k < len(args) and p != "~":
                local[p] = args[k]
        local["nargin"] = mat(float(min(len(args), len(params))) if "varargin" not in params else float(len(args)))
        local["nargout"] = mat(float(nargout))
        self.depth += 1
        if self.depth > 256:
            raise MError("Maximum recursion depth reached.")
        saved_line = self.line
        try:
            self.block(fdef["body"], local)
        except _Return:
            pass
        except MError as e:
            if e.line is not None and not getattr(e, "where", None):
                e.where = fdef["name"]
            raise
        finally:
            self.depth -= 1
            self.line = saved_line
        res = []
        want = max(nargout, 1) if outs else 0
        for o in outs[:want] if outs[:want] else []:
            if o == "varargout":
                vo = local.get("varargout")
                res.extend(list(vo.a.reshape(-1)) if isinstance(vo, Cell) else [])
                continue
            if o not in local:
                if nargout == 0 and o == outs[0]:
                    return None
                raise MError(f"Output argument \"{o}\" (and possibly others) not assigned a value in the call to \"{fdef['name']}\".")
            res.append(local[o])
        if not res:
            return None
        return tuple(res) if nargout > 1 else res[0]


def fill_cells(a):
    """Cells grown by an assignment hold [] where nothing was put."""
    for k in range(a.size):
        if a.flat[k] is None:
            a.flat[k] = empty()
    return a


# ---------------------------------------------------------------- built-in functions
# each takes (interp, args, nargout) and returns a value, a tuple of values (several outputs) or None

BUILTINS = {}
UNSUPPORTED = {}


def bi(*names):
    def deco(f):
        for n in names:
            BUILTINS[n] = f
        return f
    return deco


def need(a, n, name="this function"):
    if len(a) < n:
        raise MError("Not enough input arguments.")


def size_args(a):
    """zeros(n), zeros(m, n), zeros([m n]), zeros(size(A)), zeros(m, n, 'like', x)"""
    nums = []
    for v in a:
        if isinstance(v, Char):
            break
        nums.append(v)
    if not nums:
        return (1, 1)
    if len(nums) == 1:
        v = mat(nums[0])
        if v.size == 1:
            n = max(int(np.real(v.flat[0])), 0)
            return (n, n)
        vals = [max(int(x), 0) for x in np.real(v.reshape(-1))]
        if len(vals) > 2 and any(x != 1 for x in vals[2:]):
            raise MError("Arrays of more than two dimensions are not available here.", unsupported=True)
        return (vals[0], vals[1])
    vals = [max(intval(x, "size"), 0) for x in nums]
    if len(vals) > 2 and any(x != 1 for x in vals[2:]):
        raise MError("Arrays of more than two dimensions are not available here.", unsupported=True)
    return (vals[0], vals[1])


def filled(value, dtype=float):
    def f(it, a, nout):
        m, n = size_args(a)
        out = np.empty((m, n), dtype=dtype)
        out[...] = value
        return out
    return f


BUILTINS["zeros"] = filled(0.0)
BUILTINS["ones"] = filled(1.0)
BUILTINS["Inf"] = BUILTINS["inf"] = filled(np.inf)
BUILTINS["NaN"] = BUILTINS["nan"] = BUILTINS["NA"] = filled(np.nan)
BUILTINS["true"] = filled(True, bool)
BUILTINS["false"] = filled(False, bool)


@bi("pi")
def _pi(it, a, nout):
    return filled(np.pi)(it, a, nout)


@bi("eps")
def _eps(it, a, nout):
    if a and not isinstance(a[0], Char):
        return np.spacing(np.abs(num(a[0])))
    return mat(np.finfo(float).eps)


@bi("i", "j", "1i")
def _i(it, a, nout):
    return np.array([[1j]])


@bi("e")
def _e(it, a, nout):
    return filled(math.e)(it, a, nout)


@bi("flintmax")
def _flintmax(it, a, nout):
    return mat(2.0 ** 53)


@bi("realmax")
def _realmax(it, a, nout):
    return mat(np.finfo(float).max)


@bi("realmin")
def _realmin(it, a, nout):
    return mat(np.finfo(float).tiny)


INT_RANGES = {"int8": (-2 ** 7, 2 ** 7 - 1), "uint8": (0, 2 ** 8 - 1), "int16": (-2 ** 15, 2 ** 15 - 1),
              "uint16": (0, 2 ** 16 - 1), "int32": (-2 ** 31, 2 ** 31 - 1), "uint32": (0, 2 ** 32 - 1),
              "int64": (-2 ** 63, 2 ** 63 - 1), "uint64": (0, 2 ** 64 - 1)}


@bi("intmax", "intmin")
def _intlim(it, a, nout):
    kind = text(a[0]) if a else "int32"
    lo, hi = INT_RANGES[kind]
    return mat(float(hi))


def _int_cast(kind):
    lo, hi = INT_RANGES[kind]

    def f(it, a, nout):
        A = np.real(num(a[0]))
        return np.clip(np.sign(A) * np.floor(np.abs(A) + 0.5), lo, hi)
    return f


for _k in INT_RANGES:
    BUILTINS[_k] = _int_cast(_k)


@bi("double", "single")
def _double(it, a, nout):
    need(a, 1)
    return num(a[0])


@bi("logical")
def _logical(it, a, nout):
    A = mat(a[0])
    if A.dtype.kind in "fc" and np.any(np.isnan(A)):
        raise MError("NaN's cannot be converted to logicals.")
    return A != 0


@bi("eye")
def _eye(it, a, nout):
    m, n = size_args(a)
    return np.eye(m, n)


@bi("rand")
def _rand(it, a, nout):
    m, n = size_args(a)
    return np.random.random((m, n))


@bi("randn")
def _randn(it, a, nout):
    m, n = size_args(a)
    return np.random.standard_normal((m, n))


@bi("randi")
def _randi(it, a, nout):
    need(a, 1)
    lim = np.real(mat(a[0])).reshape(-1)
    lo, hi = (1, int(lim[0])) if lim.size == 1 else (int(lim[0]), int(lim[1]))
    m, n = size_args(a[1:])
    return np.random.randint(lo, hi + 1, size=(m, n)).astype(float)


@bi("randperm")
def _randperm(it, a, nout):
    n = intval(a[0])
    p = np.random.permutation(n) + 1.0
    return p[:intval(a[1])].reshape(1, -1) if len(a) > 1 else p.reshape(1, -1)


@bi("rng")
def _rng(it, a, nout):
    if not a:
        return None
    v = a[0]
    if isinstance(v, Char):
        if v.s in ("default",):
            np.random.seed(0)
        elif v.s == "shuffle":
            np.random.seed(None)
        return None
    np.random.seed(intval(v) % (2 ** 32))
    return None


@bi("linspace")
def _linspace(it, a, nout):
    need(a, 2)
    n = intval(a[2]) if len(a) > 2 else 100
    return np.linspace(float(np.real(scalar(a[0]))), float(np.real(scalar(a[1]))), max(n, 0)).reshape(1, -1)


@bi("logspace")
def _logspace(it, a, nout):
    n = intval(a[2]) if len(a) > 2 else 50
    return np.logspace(float(scalar(a[0])), float(scalar(a[1])), n).reshape(1, -1)


@bi("colon")
def _colon(it, a, nout):
    return colon_range(a[0], a[1] if len(a) == 3 else None, a[-1])


def shape_of(v):
    if isinstance(v, Cell):
        return v.a.shape
    if isinstance(v, Char):
        return (1, len(v.s)) if v.s or v.dq else (0, 0)
    if isinstance(v, (Struct, Func, Handle)):
        return (1, 1)
    return mat(v).shape


@bi("size")
def _size(it, a, nout):
    need(a, 1)
    sh = shape_of(a[0])
    if len(a) > 1:
        d = intval(a[1])
        return mat(float(sh[d - 1] if d <= 2 else 1))
    if nout > 1:
        vals = list(sh) + [1] * (nout - 2)
        return tuple(mat(float(x)) for x in vals[:nout])
    return np.array([sh], dtype=float)


@bi("numel")
def _numel(it, a, nout):
    sh = shape_of(a[0])
    return mat(float(sh[0] * sh[1]))


@bi("length")
def _length(it, a, nout):
    sh = shape_of(a[0])
    return mat(0.0 if 0 in sh else float(max(sh)))


@bi("ndims")
def _ndims(it, a, nout):
    return mat(2.0)


@bi("rows")
def _rows(it, a, nout):
    return mat(float(shape_of(a[0])[0]))


@bi("columns")
def _columns(it, a, nout):
    return mat(float(shape_of(a[0])[1]))


def _shape_test(fn):
    def f(it, a, nout):
        need(a, 1)
        return np.array([[bool(fn(shape_of(a[0])))]])
    return f


BUILTINS["isempty"] = lambda it, a, nout: np.array([[is_empty(a[0])]])
BUILTINS["isscalar"] = _shape_test(lambda s: s == (1, 1))
BUILTINS["isvector"] = _shape_test(lambda s: min(s) == 1 and len(s) == 2)
BUILTINS["isrow"] = _shape_test(lambda s: s[0] == 1)
BUILTINS["iscolumn"] = _shape_test(lambda s: s[1] == 1)
BUILTINS["ismatrix"] = _shape_test(lambda s: True)
BUILTINS["issquare"] = _shape_test(lambda s: s[0] == s[1])


def _type_test(fn):
    def f(it, a, nout):
        need(a, 1)
        return np.array([[bool(fn(a[0]))]])
    return f


BUILTINS["isnumeric"] = _type_test(lambda v: isinstance(v, np.ndarray) and v.dtype != bool)
BUILTINS["isfloat"] = BUILTINS["isnumeric"]
BUILTINS["isreal"] = _type_test(lambda v: not (isinstance(v, np.ndarray) and v.dtype.kind == "c"))
BUILTINS["islogical"] = _type_test(lambda v: isinstance(v, np.ndarray) and v.dtype == bool)
BUILTINS["ischar"] = _type_test(lambda v: isinstance(v, Char) and not v.dq)
BUILTINS["isstring"] = _type_test(lambda v: isinstance(v, Char) and v.dq)
BUILTINS["iscell"] = _type_test(lambda v: isinstance(v, Cell))
BUILTINS["isstruct"] = _type_test(lambda v: isinstance(v, Struct))
BUILTINS["is_function_handle"] = _type_test(lambda v: isinstance(v, Func))
BUILTINS["iscellstr"] = _type_test(lambda v: isinstance(v, Cell) and all(isinstance(x, Char) for x in v.a.reshape(-1)))


@bi("isa")
def _isa(it, a, nout):
    want = text(a[1])
    c = cls(a[0])
    ok = c == want or (want == "numeric" and c == "double") or (want == "float" and c == "double")
    return np.array([[ok]])


@bi("class")
def _class(it, a, nout):
    return Char(cls(a[0]))


def _elem(fn):
    def f(it, a, nout):
        need(a, 1)
        if isinstance(a[0], (Cell, Struct, Func)):
            raise MError(f"This function does not take a {cls(a[0])}.")
        return tidy(fn(num(a[0])))
    return f


def _round(A):
    if A.dtype.kind == "c":
        return _round(A.real) + 1j * _round(A.imag)
    return np.sign(A) * np.floor(np.abs(A) + 0.5)


for _name, _fn in {
    "abs": np.abs, "sqrt": np.emath.sqrt, "exp": np.exp, "log": np.emath.log, "log2": np.emath.log2,
    "log10": np.emath.log10, "log1p": np.log1p, "expm1": np.expm1,
    "sin": np.sin, "cos": np.cos, "tan": np.tan, "asin": np.emath.arcsin, "acos": np.emath.arccos, "atan": np.arctan,
    "sinh": np.sinh, "cosh": np.cosh, "tanh": np.tanh, "asinh": np.arcsinh, "acosh": np.arccosh, "atanh": np.arctanh,
    "sec": lambda x: 1 / np.cos(x), "csc": lambda x: 1 / np.sin(x), "cot": lambda x: 1 / np.tan(x),
    "sind": lambda x: np.sin(np.deg2rad(x)), "cosd": lambda x: np.cos(np.deg2rad(x)),
    "tand": lambda x: np.tan(np.deg2rad(x)), "deg2rad": np.deg2rad, "rad2deg": np.rad2deg,
    "floor": np.floor, "ceil": np.ceil, "fix": np.trunc, "sign": np.sign,
    "real": np.real, "imag": np.imag, "conj": np.conj, "angle": np.angle,
    "isnan": np.isnan, "isinf": np.isinf, "isfinite": np.isfinite,
    "gamma": lambda x: np.vectorize(math.gamma)(x) if x.size else x,
    "erf": lambda x: np.vectorize(math.erf)(x) if x.size else x,
    "erfc": lambda x: np.vectorize(math.erfc)(x) if x.size else x,
    "nextpow2": lambda x: np.ceil(np.log2(np.abs(x))),
}.items():
    BUILTINS[_name] = _elem(_fn)


@bi("round")
def _round_b(it, a, nout):
    A = num(a[0])
    if len(a) > 1:
        d = intval(a[1])
        return _round(A * 10.0 ** d) / 10.0 ** d
    return _round(A)


@bi("mod")
def _mod(it, a, nout):
    need(a, 2)
    A, B = np.real(num(a[0])), np.real(num(a[1]))
    check_sizes(A, B)
    with np.errstate(all="ignore"):
        r = A - np.floor(A / B) * B
    r = np.where(B == 0, A, r)
    return np.where(np.abs(r - B) < 1e-12 * np.maximum(np.abs(B), 1), 0.0, r) if np.any(B != 0) else r


@bi("rem")
def _rem(it, a, nout):
    need(a, 2)
    A, B = np.real(num(a[0])), np.real(num(a[1]))
    check_sizes(A, B)
    with np.errstate(all="ignore"):
        return A - np.trunc(A / B) * B


@bi("atan2")
def _atan2(it, a, nout):
    return np.arctan2(np.real(num(a[0])), np.real(num(a[1])))


@bi("hypot")
def _hypot(it, a, nout):
    return np.hypot(num(a[0]), num(a[1]))


@bi("complex")
def _complex(it, a, nout):
    return num(a[0]) + 1j * (num(a[1]) if len(a) > 1 else 0)


@bi("factorial")
def _factorial(it, a, nout):
    A = num(a[0])
    return np.vectorize(lambda x: float(math.factorial(int(x))) if x == int(x) and x >= 0 else math.nan)(A) if A.size else A


@bi("nchoosek")
def _nchoosek(it, a, nout):
    v, k = mat(a[0]), intval(a[1])
    if v.size == 1:
        return mat(float(math.comb(int(v.flat[0]), k)))
    import itertools
    combos = list(itertools.combinations(v.reshape(-1).tolist(), k))
    return np.array(combos, dtype=float).reshape(len(combos), k)


@bi("gcd")
def _gcd(it, a, nout):
    return np.gcd(np.real(num(a[0])).astype(np.int64), np.real(num(a[1])).astype(np.int64)).astype(float)


@bi("lcm")
def _lcm(it, a, nout):
    return np.lcm(np.real(num(a[0])).astype(np.int64), np.real(num(a[1])).astype(np.int64)).astype(float)


@bi("primes")
def _primes(it, a, nout):
    n = int(scalar(a[0]))
    sieve = np.ones(max(n + 1, 2), dtype=bool)
    sieve[:2] = False
    for k in range(2, int(n ** 0.5) + 1):
        if sieve[k]:
            sieve[k * k::k] = False
    return (np.nonzero(sieve)[0] + 0.0).reshape(1, -1)


@bi("isprime")
def _isprime(it, a, nout):
    A = num(a[0])

    def p(x):
        x = int(x)
        if x < 2:
            return False
        return all(x % k for k in range(2, int(x ** 0.5) + 1))
    return np.vectorize(p, otypes=[bool])(A) if A.size else A.astype(bool)


# ---- reductions

def first_axis(A):
    return 0 if A.shape[0] != 1 else 1


def dim_axis(A, a, k):
    """The axis a reduction works along: the dim argument at position k, else the first non-singleton one."""
    if len(a) > k and not isinstance(a[k], Char) and not is_empty(a[k]):
        return intval(a[k], "dimension") - 1
    return first_axis(A)


def _reduce(fn, empty_value, keep_bool=False):
    def f(it, a, nout):
        need(a, 1)
        A = mat(a[0]) if keep_bool else num(a[0])
        if A.shape == (0, 0) and not (len(a) > 1 and not isinstance(a[1], Char)):
            return mat(empty_value)
        ax = dim_axis(A, a, 1)
        if ax > 1:
            return A
        return tidy(fn(A, ax))
    return f


BUILTINS["sum"] = _reduce(lambda A, ax: np.sum(A, axis=ax, keepdims=True), 0.0)
BUILTINS["prod"] = _reduce(lambda A, ax: np.prod(A, axis=ax, keepdims=True), 1.0)
BUILTINS["mean"] = _reduce(lambda A, ax: np.mean(A, axis=ax, keepdims=True), np.nan)
BUILTINS["median"] = _reduce(lambda A, ax: np.median(A, axis=ax, keepdims=True), np.nan)
BUILTINS["cumsum"] = _reduce(lambda A, ax: np.cumsum(A, axis=ax), 0.0)
BUILTINS["cumprod"] = _reduce(lambda A, ax: np.cumprod(A, axis=ax), 1.0)
BUILTINS["any"] = _reduce(lambda A, ax: np.any(A != 0, axis=ax, keepdims=True), False, True)
BUILTINS["all"] = _reduce(lambda A, ax: np.all(A != 0, axis=ax, keepdims=True), True, True)
BUILTINS["nnz"] = lambda it, a, nout: mat(float(np.count_nonzero(mat(a[0]))))


@bi("mode")
def _mode(it, a, nout):
    A = num(a[0])
    ax = dim_axis(A, a, 1)

    def m(v):
        vals, counts = np.unique(v, return_counts=True)
        return vals[np.argmax(counts)] if vals.size else np.nan
    return np.apply_along_axis(m, ax, A).reshape((1, -1) if ax == 0 else (-1, 1))


def _spread(kind):
    def f(it, a, nout):
        A = num(a[0])
        w = 0 if len(a) < 2 or is_empty(a[1]) else intval(a[1])
        ax = dim_axis(A, a, 2)
        n = A.shape[ax]
        ddof = 0 if (w == 1 or n == 1) else 1
        r = np.var(A, axis=ax, ddof=ddof, keepdims=True)
        return r if kind == "var" else np.sqrt(r)
    return f


BUILTINS["std"] = _spread("std")
BUILTINS["var"] = _spread("var")


def _extreme(which):
    pick, argpick, both = (np.nanmax, np.nanargmax, np.fmax) if which == "max" else (np.nanmin, np.nanargmin, np.fmin)

    def f(it, a, nout):
        need(a, 1)
        if len(a) >= 2 and not is_empty(a[1]):
            A, B = num(a[0]), num(a[1])
            check_sizes(A, B)
            return both(A, B)
        A = num(a[0])
        if A.size == 0:
            return (empty(), empty()) if nout > 1 else empty()
        ax = dim_axis(A, a, 2)
        key = np.abs(A) if A.dtype.kind == "c" else A
        with np.errstate(all="ignore"):
            allnan = np.all(np.isnan(key), axis=ax, keepdims=True)
            safe = np.where(np.isnan(key), -np.inf if which == "max" else np.inf, key)
            idx = np.argmax(safe, axis=ax) if which == "max" else np.argmin(safe, axis=ax)
        idx = np.expand_dims(idx, ax)
        vals = np.take_along_axis(A, idx, axis=ax)
        vals = np.where(allnan, np.nan, vals)
        if nout > 1:
            return vals, idx + 1.0
        return vals
    return f


BUILTINS["max"] = _extreme("max")
BUILTINS["min"] = _extreme("min")


@bi("bounds")
def _bounds(it, a, nout):
    A = num(a[0])
    return mat(np.nanmin(A)), mat(np.nanmax(A))


@bi("sort")
def _sort(it, a, nout):
    need(a, 1)
    desc = any(isinstance(x, Char) and x.s.lower() == "descend" for x in a[1:])
    v = a[0]
    if isinstance(v, Cell):
        items = [text(x) for x in v.a.reshape(-1, order="F")]
        order = sorted(range(len(items)), key=lambda k: items[k], reverse=desc)
        res = Cell.of([Char(items[k]) for k in order], row=v.a.shape[0] == 1)
        return (res, np.array([[k + 1.0 for k in order]])) if nout > 1 else res
    if isinstance(v, Char):
        s = "".join(sorted(v.s, reverse=desc))
        return Char(s)
    A = num(v)
    nums = [x for x in a[1:] if not isinstance(x, Char)]
    ax = intval(nums[0]) - 1 if nums else first_axis(A)
    key = np.abs(A) if A.dtype.kind == "c" else A
    idx = np.argsort(-key if desc else key, axis=ax, kind="stable")
    if desc:
        # NaN last when descending, as MATLAB
        idx = np.argsort(np.where(np.isnan(key), np.inf, -key), axis=ax, kind="stable")
    vals = np.take_along_axis(A, idx, axis=ax)
    return (vals, idx + 1.0) if nout > 1 else vals


@bi("sortrows")
def _sortrows(it, a, nout):
    A = num(a[0])
    cols = [int(c) for c in np.real(mat(a[1])).reshape(-1)] if len(a) > 1 and not isinstance(a[1], Char) else list(range(1, A.shape[1] + 1))
    desc_all = len(a) > 1 and isinstance(a[-1], Char) and a[-1].s.lower() == "descend"
    keys = []
    for c in reversed(cols):
        col = A[:, abs(c) - 1]
        keys.append(-col if (c < 0 or desc_all) else col)
    idx = np.lexsort(keys) if keys else np.arange(A.shape[0])
    return (A[idx], (idx + 1.0).reshape(-1, 1)) if nout > 1 else A[idx]


@bi("unique")
def _unique(it, a, nout):
    v = a[0]
    stable = any(isinstance(x, Char) and x.s == "stable" for x in a[1:])
    if isinstance(v, Cell):
        items = [text(x) for x in v.a.reshape(-1, order="F")]
        seen = list(dict.fromkeys(items)) if stable else sorted(set(items))
        return Cell.of([Char(s) for s in seen], row=v.a.shape[0] == 1 and v.a.size > 1)
    A = num(v)
    flat = A.reshape(-1, order="F")
    vals, first, inv = np.unique(flat, return_index=True, return_inverse=True)
    if stable:
        order = np.sort(first)
        vals = flat[order]
        first = order
        remap = {x: k for k, x in enumerate(vals.tolist())}
        inv = np.array([remap[x] for x in flat.tolist()])
    row = A.shape[0] == 1
    C = vals.reshape(1, -1) if row else vals.reshape(-1, 1)
    if nout > 1:
        return C, (first + 1.0).reshape(-1, 1), (inv + 1.0).reshape(-1, 1)
    return C


@bi("find")
def _find(it, a, nout):
    A = mat(a[0])
    flat = A.reshape(-1, order="F")
    pos = np.nonzero(flat)[0]
    if len(a) > 1:
        k = intval(a[1])
        last = len(a) > 2 and text(a[2]) == "last"
        pos = pos[-k:] if last else pos[:k]
    if nout > 1:
        r, c = pos % A.shape[0], pos // A.shape[0]
        out = [(r + 1.0).reshape(-1, 1), (c + 1.0).reshape(-1, 1)]
        if nout > 2:
            out.append(flat[pos].reshape(-1, 1))
        return tuple(out)
    res = pos + 1.0
    return res.reshape(1, -1) if A.shape[0] == 1 and A.shape[1] != 1 else res.reshape(-1, 1) if res.size or A.size else np.zeros((0, 0))


@bi("diff")
def _diff(it, a, nout):
    A = num(a[0])
    n = intval(a[1]) if len(a) > 1 and not is_empty(a[1]) else 1
    ax = intval(a[2]) - 1 if len(a) > 2 else first_axis(A)
    if A.shape[ax] <= n:
        return np.zeros((1, 0)) if ax == 1 else np.zeros((0, A.shape[1]))
    return np.diff(A, n=n, axis=ax)


@bi("trapz")
def _trapz(it, a, nout):
    if len(a) == 1:
        y = num(a[0]).reshape(-1)
        x = np.arange(y.size, dtype=float)
    else:
        x, y = num(a[0]).reshape(-1), num(a[1]).reshape(-1)
    return mat(float(np.sum((x[1:] - x[:-1]) * (y[1:] + y[:-1]) / 2)))


@bi("cumtrapz")
def _cumtrapz(it, a, nout):
    if len(a) == 1:
        y = num(a[0])
        x = np.arange(y.size, dtype=float)
    else:
        x, y = num(a[0]).reshape(-1), num(a[1])
    flat = y.reshape(-1)
    c = np.concatenate([[0.0], np.cumsum((x[1:] - x[:-1]) * (flat[1:] + flat[:-1]) / 2)])
    return c.reshape(y.shape)


@bi("histcounts")
def _histcounts(it, a, nout):
    x = num(a[0]).reshape(-1)
    bins = 10
    if len(a) > 1 and not isinstance(a[1], Char):
        b = num(a[1]).reshape(-1)
        bins = int(b[0]) if b.size == 1 else b
    counts, edges = np.histogram(x[np.isfinite(x)], bins=bins)
    res = counts.astype(float).reshape(1, -1)
    return (res, edges.reshape(1, -1)) if nout > 1 else res


# ---- matrices and linear algebra

@bi("transpose")
def _transpose(it, a, nout):
    return mat(a[0]).T


@bi("ctranspose")
def _ctranspose(it, a, nout):
    return np.conj(mat(a[0])).T


@bi("reshape")
def _reshape(it, a, nout):
    v = a[0]
    dims = []
    for x in a[1:]:
        if is_empty(x):
            dims.append(-1)
        else:
            dims.extend(int(d) for d in np.real(mat(x)).reshape(-1))
    while len(dims) > 2 and dims[-1] == 1:
        dims.pop()
    if len(dims) != 2:
        raise MError("Arrays of more than two dimensions are not available here.", unsupported=True)
    if isinstance(v, Cell):
        return Cell(v.a.reshape(dims, order="F"))
    A = mat(v)
    try:
        return A.reshape(dims, order="F")
    except ValueError:
        raise MError(f"Number of elements must not change: {A.size} elements cannot be {dims[0]}x{dims[1]}.")


@bi("repmat")
def _repmat(it, a, nout):
    m, n = size_args(a[1:])
    v = a[0]
    if isinstance(v, Char):
        if m != 1:
            raise MError("Several lines of text in one char array are not available here.", unsupported=True)
        return Char(v.s * n)
    if isinstance(v, Cell):
        return Cell(np.tile(v.a, (m, n)))
    return np.tile(mat(v), (m, n))


@bi("cat")
def _cat(it, a, nout):
    d = intval(a[0])
    items = a[1:]
    return concat([items] if d == 2 else [[x] for x in items])


@bi("horzcat")
def _horzcat(it, a, nout):
    return concat([list(a)])


@bi("vertcat")
def _vertcat(it, a, nout):
    return concat([[x] for x in a])


@bi("fliplr")
def _fliplr(it, a, nout):
    v = a[0]
    if isinstance(v, Char):
        return Char(v.s[::-1], v.dq)
    if isinstance(v, Cell):
        return Cell(v.a[:, ::-1])
    return mat(v)[:, ::-1].copy()


@bi("flipud")
def _flipud(it, a, nout):
    v = a[0]
    if isinstance(v, Cell):
        return Cell(v.a[::-1, :])
    return mat(v)[::-1, :].copy()


@bi("flip")
def _flip(it, a, nout):
    v = a[0]
    if isinstance(v, Char):
        return Char(v.s[::-1], v.dq)
    A = mat(v) if not isinstance(v, Cell) else v.a
    ax = intval(a[1]) - 1 if len(a) > 1 else first_axis(A)
    r = np.flip(A, axis=ax).copy()
    return Cell(r) if isinstance(v, Cell) else r


@bi("rot90")
def _rot90(it, a, nout):
    return np.rot90(mat(a[0]), intval(a[1]) if len(a) > 1 else 1).copy()


@bi("circshift")
def _circshift(it, a, nout):
    A = mat(a[0])
    k = np.real(mat(a[1])).reshape(-1).astype(int)
    if k.size == 2:
        return np.roll(np.roll(A, k[0], axis=0), k[1], axis=1)
    ax = intval(a[2]) - 1 if len(a) > 2 else first_axis(A)
    return np.roll(A, int(k[0]), axis=ax)


@bi("squeeze")
def _squeeze(it, a, nout):
    return a[0]


@bi("diag")
def _diag(it, a, nout):
    A = mat(a[0])
    k = intval(a[1]) if len(a) > 1 else 0
    if min(A.shape) == 1:
        return np.diag(A.reshape(-1), k)
    return np.diag(A, k).reshape(-1, 1).copy()


@bi("triu")
def _triu(it, a, nout):
    return np.triu(mat(a[0]), intval(a[1]) if len(a) > 1 else 0)


@bi("tril")
def _tril(it, a, nout):
    return np.tril(mat(a[0]), intval(a[1]) if len(a) > 1 else 0)


@bi("trace")
def _trace(it, a, nout):
    return mat(np.trace(num(a[0])))


@bi("kron")
def _kron(it, a, nout):
    return np.kron(num(a[0]), num(a[1]))


@bi("inv")
def _inv(it, a, nout):
    A = num(a[0])
    if A.shape[0] != A.shape[1]:
        raise MError("Matrix must be square.")
    try:
        if np.linalg.cond(A) > 1e15:
            it.write("Warning: Matrix is singular to working precision.\n")
            return np.full(A.shape, np.inf)
        return np.linalg.inv(A)
    except np.linalg.LinAlgError:
        it.write("Warning: Matrix is singular to working precision.\n")
        return np.full(A.shape, np.inf)


@bi("pinv")
def _pinv(it, a, nout):
    return np.linalg.pinv(num(a[0]))


@bi("det")
def _det(it, a, nout):
    A = num(a[0])
    if A.shape[0] != A.shape[1]:
        raise MError("Matrix must be square.")
    return mat(tidy(np.array([[np.linalg.det(A)]])))


@bi("rank")
def _rank(it, a, nout):
    return mat(float(np.linalg.matrix_rank(num(a[0]))))


@bi("cond")
def _cond(it, a, nout):
    return mat(np.linalg.cond(num(a[0])))


@bi("norm")
def _norm(it, a, nout):
    A = num(a[0])
    p = 2
    if len(a) > 1:
        p = "fro" if isinstance(a[1], Char) and a[1].s == "fro" else ("inf" if isinstance(a[1], Char) else float(np.real(scalar(a[1]))))
        if p == "inf" or p == np.inf:
            p = np.inf
    if min(A.shape) == 1:
        v = A.reshape(-1)
        return mat(np.linalg.norm(v, None if p == "fro" else p))
    return mat(np.linalg.norm(A, p if p != 2 else 2))


@bi("dot")
def _dot(it, a, nout):
    A, B = num(a[0]).reshape(-1), num(a[1]).reshape(-1)
    if A.size != B.size:
        raise MError("Vectors must be the same length.")
    return mat(tidy(np.array([[np.sum(np.conj(A) * B)]])))


@bi("cross")
def _cross(it, a, nout):
    A, B = num(a[0]), num(a[1])
    r = np.cross(A.reshape(-1), B.reshape(-1))
    return r.reshape(A.shape)


@bi("eig")
def _eig(it, a, nout):
    A = num(a[0])
    sym = np.allclose(A, A.conj().T)
    w, V = np.linalg.eigh(A) if sym else np.linalg.eig(A)
    if not sym and not np.any(np.imag(w)):
        order = np.argsort(np.real(w))                 # real eigenvalues smallest first, as MATLAB lists them
        w, V = np.real(w)[order], V[:, order]
    if nout > 1:
        return tidy(V), tidy(np.diag(w))
    return tidy(np.asarray(w).reshape(-1, 1))


@bi("svd")
def _svd(it, a, nout):
    A = num(a[0])
    if nout > 1:
        U, s, Vh = np.linalg.svd(A)
        S = np.zeros(A.shape)
        S[:len(s), :len(s)] = np.diag(s)
        return U, S, Vh.conj().T
    return np.linalg.svd(A, compute_uv=False).reshape(-1, 1)


@bi("qr")
def _qr(it, a, nout):
    Q, R = np.linalg.qr(num(a[0]), mode="complete")
    return (Q, R) if nout > 1 else R


@bi("chol")
def _chol(it, a, nout):
    try:
        return np.linalg.cholesky(num(a[0])).conj().T
    except np.linalg.LinAlgError:
        raise MError("Matrix must be positive definite.")


@bi("null")
def _null(it, a, nout):
    A = num(a[0])
    u, s, vh = np.linalg.svd(A)
    rank = int((s > max(A.shape) * np.finfo(float).eps * (s[0] if s.size else 0)).sum())
    return vh[rank:].conj().T.copy()


@bi("meshgrid")
def _meshgrid(it, a, nout):
    x = num(a[0]).reshape(-1)
    y = num(a[1]).reshape(-1) if len(a) > 1 else x
    X, Y = np.meshgrid(x, y)
    return (X, Y) if nout > 1 else X


@bi("polyfit")
def _polyfit(it, a, nout):
    x, y, n = num(a[0]).reshape(-1), num(a[1]).reshape(-1), intval(a[2])
    return np.polyfit(x, y, n).reshape(1, -1)


@bi("polyval")
def _polyval(it, a, nout):
    p = num(a[0]).reshape(-1)
    X = num(a[1])
    return tidy(np.polyval(p, X))


@bi("roots")
def _roots(it, a, nout):
    p = num(a[0]).reshape(-1)
    return tidy(np.roots(p).reshape(-1, 1)) if p.size > 1 else np.zeros((0, 1))


@bi("poly")
def _poly(it, a, nout):
    A = num(a[0])
    return tidy(np.poly(A.reshape(-1) if min(A.shape) == 1 else A).reshape(1, -1))


@bi("polyder")
def _polyder(it, a, nout):
    return np.polyder(num(a[0]).reshape(-1)).reshape(1, -1)


@bi("polyint")
def _polyint(it, a, nout):
    return np.polyint(num(a[0]).reshape(-1)).reshape(1, -1)


@bi("interp1")
def _interp1(it, a, nout):
    x, y, xi = num(a[0]).reshape(-1), num(a[1]).reshape(-1), num(a[2])
    method = text(a[3]).lower() if len(a) > 3 and isinstance(a[3], Char) else "linear"
    order = np.argsort(x)
    x, y = x[order], y[order]
    flat = xi.reshape(-1)
    if method == "linear":
        r = np.interp(flat, x, y, left=np.nan, right=np.nan)
    elif method == "nearest":
        r = y[np.clip(np.abs(flat[:, None] - x[None, :]).argmin(axis=1), 0, x.size - 1)]
    elif method in ("previous", "next"):
        k = np.searchsorted(x, flat, side="right") - 1 if method == "previous" else np.searchsorted(x, flat, side="left")
        k = np.clip(k, 0, x.size - 1)
        r = y[k]
    else:
        raise MError(f"interp1 with '{method}' is not available here: use 'linear', 'nearest', 'previous' or 'next'.",
                     unsupported=True)
    if len(a) > 4 and isinstance(a[4], Char) and a[4].s == "extrap" and method == "linear":
        r = np.interp(flat, x, y)
    return r.reshape(xi.shape)


@bi("normpdf")
def _normpdf(it, a, nout):
    X = num(a[0])
    mu = num(a[1]) if len(a) > 1 else 0.0
    s = num(a[2]) if len(a) > 2 else 1.0
    return np.exp(-0.5 * ((X - mu) / s) ** 2) / (s * math.sqrt(2 * math.pi))


@bi("normcdf")
def _normcdf(it, a, nout):
    X = num(a[0])
    mu = num(a[1]) if len(a) > 1 else 0.0
    s = num(a[2]) if len(a) > 2 else 1.0
    z = (X - mu) / (s * math.sqrt(2))
    return 0.5 * (1 + np.vectorize(math.erf)(z)) if z.size else z


# ---- text, printing and conversion

ESCAPES = {"n": "\n", "t": "\t", "\\": "\\", "r": "\r", "a": "\a", "b": "\b", "f": "\f", "v": "\v", '"': '"', "'": "'"}
FMT_RE = re.compile(r"%(?:(\d+)\$)?([-+ 0#]*)(\*|\d+)?(?:\.(\*|\d+))?([diouxXfFeEgGcs%])")


def unescape(fmt):
    out, i = [], 0
    while i < len(fmt):
        c = fmt[i]
        if c == "\\" and i + 1 < len(fmt):
            n = fmt[i + 1]
            if n in ESCAPES:
                out.append(ESCAPES[n])
                i += 2
                continue
            if n == "x":
                m = re.match(r"[0-9a-fA-F]+", fmt[i + 2:])
                if m:
                    out.append(chr(int(m.group(0), 16)))
                    i += 2 + m.end()
                    continue
        out.append(c)
        i += 1
    return "".join(out)


def fmt_number(x):
    if math.isnan(x):
        return "NaN"
    if math.isinf(x):
        return "Inf" if x > 0 else "-Inf"
    return None


def format_one(flags, width, prec, conv, v):
    spec = "%" + flags + (width or "") + ("." + prec if prec is not None else "")
    if conv == "c":
        return (spec + "s") % (v if isinstance(v, str) else chr(int(v)))
    if conv == "s":
        if isinstance(v, str):
            return (spec + "s") % v
        if math.isfinite(v) and float(v) == int(v) and 0 <= v < 0x110000:
            return (spec + "s") % chr(int(v))            # as MATLAB: sprintf('%s', 65) is 'A'
        return (re.sub(r"\.\d+", "", spec) + "s") % ("%e" % v if math.isfinite(v) else fmt_number(v))
    if isinstance(v, str):
        return (re.sub(r"\.\d+", "", spec) + "s") % v
    v = float(v)
    special = fmt_number(v)
    if special is not None:
        return (re.sub(r"\.\d+", "", spec).replace("0", "") + "s") % special
    if conv in "diu":
        if v != int(v):
            return (spec + "e") % v
        return (spec + "d") % int(v)
    if conv in "oxX":
        return (spec + conv) % int(v)
    return (spec + conv) % v


def mformat(fmt, args):
    fmt = unescape(fmt)
    items = []
    for v in args:
        if isinstance(v, Char):
            items.append(v.s)
        elif isinstance(v, (Cell, Struct, Func)):
            raise MError(f"sprintf and fprintf do not take a {cls(v)} argument: use c{{:}} or a field.")
        else:
            A = mat(v)
            flat = np.real(A).reshape(-1, order="F") if A.dtype.kind == "c" else A.reshape(-1, order="F")
            items.extend(float(x) for x in flat)
    specs = list(FMT_RE.finditer(fmt))
    consuming = [m for m in specs if m.group(5) != "%"]
    if not consuming:
        return fmt.replace("%%", "%")
    out, k = [], 0
    while True:
        pos = 0
        for m in specs:
            out.append(fmt[pos:m.start()])
            pos = m.end()
            flags, width, prec, conv = m.group(2), m.group(3), m.group(4), m.group(5)
            if conv == "%":
                out.append("%")
                continue
            if items and k >= len(items):
                return "".join(out)
            if width == "*":
                width = str(int(items[k])) if k < len(items) else ""
                k += 1
            if prec == "*":
                prec = str(int(items[k])) if k < len(items) else None
                k += 1
            if k < len(items):
                out.append(format_one(flags, width, prec, conv, items[k]))
                k += 1
        out.append(fmt[pos:])
        if not items or k >= len(items):
            break
    return "".join(out)


@bi("sprintf")
def _sprintf(it, a, nout):
    need(a, 1)
    return Char(mformat(text(a[0]), a[1:]), isinstance(a[0], Char) and a[0].dq)


@bi("fprintf")
def _fprintf(it, a, nout):
    need(a, 1)
    if len(a) > 1 and not isinstance(a[0], Char) and mat(a[0]).size == 1 and isinstance(a[1], Char):
        a = a[1:]
    if not isinstance(a[0], Char):
        it.write(show_value(a[0]) + "\n")
        return None
    it.write(mformat(a[0].s, a[1:]))
    return None


@bi("disp")
def _disp(it, a, nout):
    need(a, 1)
    v = a[0]
    if is_empty(v) and not isinstance(v, Char):
        return None
    it.write(show_value(v, it.long) + "\n")
    return None


@bi("display")
def _display(it, a, nout):
    it.write(display("ans", a[0], it.long))
    return None


def num2str_scalar(x):
    if isinstance(x, (bool, np.bool_)):
        return str(int(x))
    if isinstance(x, (complex, np.complexfloating)):
        im = num2str_scalar(abs(x.imag))
        return f"{num2str_scalar(x.real)}{'-' if x.imag < 0 else '+'}{im}i"
    x = float(x)
    special = fmt_number(x)
    if special is not None:
        return special
    if x == int(x) and abs(x) < 1e15:
        return str(int(x))
    digits = max(int(math.floor(math.log10(abs(x)))) + 5, 5) if x else 5
    return "%.*g" % (min(digits, 16), x)


@bi("num2str")
def _num2str(it, a, nout):
    need(a, 1)
    v = a[0]
    if isinstance(v, Char):
        return v
    if len(a) > 1:
        if isinstance(a[1], Char):
            return Char(mformat(a[1].s, [v]))
        p = intval(a[1])
        A = mat(v)
        return Char("  ".join("%.*g" % (p, x) for x in np.real(A).reshape(-1)))
    A = mat(v)
    if A.size == 1:
        return Char(num2str_scalar(A.flat[0]))
    rows = []
    cells = [[num2str_scalar(x) for x in row] for row in A]
    w = max((len(c) for row in cells for c in row), default=0)
    for row in cells:
        rows.append("  ".join(c.rjust(w) for c in row))
    return Char("\n".join(rows))


@bi("int2str")
def _int2str(it, a, nout):
    return _num2str(it, [_round(num(a[0]))], 1)


@bi("mat2str")
def _mat2str(it, a, nout):
    v = a[0]
    if isinstance(v, Char):
        return Char("'" + v.s.replace("'", "''") + "'")
    A = mat(v)
    p = intval(a[1]) if len(a) > 1 else 15

    def one(x):
        if A.dtype == bool:
            return "true" if x else "false"
        if isinstance(x, (complex, np.complexfloating)):
            return f"{one(x.real)}{'+' if x.imag >= 0 else '-'}{one(abs(x.imag))}i"
        special = fmt_number(float(x))
        return special if special else "%.*g" % (p, x)
    if A.size == 1:
        return Char(one(A.flat[0]))
    return Char("[" + ";".join(" ".join(one(x) for x in row) for row in A) + "]")


@bi("str2num")
def _str2num(it, a, nout):
    s = text(a[0])
    sub = Interp()
    try:
        sub.run("luennot_value__ = [" + s + "];")
        return sub.ws["luennot_value__"]
    except MError:
        return empty()


@bi("str2double")
def _str2double(it, a, nout):
    v = a[0]

    def conv(s):
        try:
            return float(s.strip().replace(",", ""))
        except ValueError:
            return math.nan
    if isinstance(v, Cell):
        return np.array([[conv(text(x)) for x in row] for row in v.a], dtype=float)
    if isinstance(v, Char):
        return mat(conv(v.s))
    return mat(math.nan)


@bi("char")
def _char(it, a, nout):
    if len(a) == 1:
        v = a[0]
        if isinstance(v, Char):
            return Char(v.s)
        if isinstance(v, Cell):
            items = [text(x) for x in v.a.reshape(-1)]
            if len(items) == 1:
                return Char(items[0])
            raise MError("Several lines of text in one char array are not available here: keep the cell array.",
                         unsupported=True)
        A = np.real(num(v))
        return Char("".join(chr(int(c)) for c in A.reshape(-1, order="F")))
    raise MError("Several lines of text in one char array are not available here: use a cell array.", unsupported=True)


@bi("string")
def _string(it, a, nout):
    v = a[0]
    if isinstance(v, Char):
        return Char(v.s, True)
    if isinstance(v, Cell):
        return Cell(v.a.copy())
    A = mat(v)
    if A.size == 1:
        return Char(num2str_scalar(A.flat[0]), True)
    return Cell(np.array([[Char(num2str_scalar(x), True) for x in row] for row in A], dtype=object))


@bi("blanks")
def _blanks(it, a, nout):
    return Char(" " * intval(a[0]))


@bi("newline")
def _newline(it, a, nout):
    return Char("\n")


def map_text(fn, v, keep_dq=True):
    if isinstance(v, Cell):
        out = np.empty(v.a.shape, dtype=object)
        for k in range(v.a.size):
            out.flat[k] = map_text(fn, v.a.flat[k])
        return Cell(out)
    if isinstance(v, Char):
        r = fn(v.s)
        return Char(r, v.dq) if isinstance(r, str) else r
    raise MError("Expected text or a cell array of text.")


@bi("upper")
def _upper(it, a, nout):
    return map_text(str.upper, a[0])


@bi("lower")
def _lower(it, a, nout):
    return map_text(str.lower, a[0])


@bi("strtrim")
def _strtrim(it, a, nout):
    return map_text(str.strip, a[0])


@bi("deblank")
def _deblank(it, a, nout):
    return map_text(str.rstrip, a[0])


@bi("strrep")
def _strrep(it, a, nout):
    old, new = text(a[1]), text(a[2])
    return map_text(lambda s: s.replace(old, new), a[0])


@bi("strcat")
def _strcat(it, a, nout):
    if any(isinstance(v, Cell) for v in a):
        n = max(v.a.size for v in a if isinstance(v, Cell))
        out = []
        for k in range(n):
            out.append(Char("".join(text(v.a.flat[k] if v.a.size > 1 else v.a.flat[0]) if isinstance(v, Cell) else text(v)
                                    for v in a)))
        return Cell.of(out)
    dq = any(isinstance(v, Char) and v.dq for v in a)
    return Char("".join((v.s if (dq or v.dq) else v.s.rstrip(" \t\n")) if isinstance(v, Char) else text(v) for v in a), dq)


@bi("strsplit")
def _strsplit(it, a, nout):
    s = text(a[0])
    if len(a) > 1 and not (isinstance(a[1], Char) and a[1].s in ("CollapseDelimiters",)):
        delims = [text(x) for x in a[1].a.reshape(-1)] if isinstance(a[1], Cell) else [unescape(text(a[1]))]
    else:
        delims = [" "]
    collapse = True
    for k in range(1, len(a) - 1):
        if isinstance(a[k], Char) and a[k].s == "CollapseDelimiters":
            collapse = is_true(a[k + 1])
    pat = "|".join(re.escape(d) for d in delims)
    parts = re.split(f"(?:{pat})+" if collapse else pat, s)
    return Cell.of([Char(p) for p in parts])


@bi("strjoin")
def _strjoin(it, a, nout):
    items = [text(x) for x in a[0].a.reshape(-1)]
    d = unescape(text(a[1])) if len(a) > 1 else " "
    return Char(d.join(items))


@bi("strcmp", "strcmpi", "strncmp", "strncmpi")
def _strcmp(it, a, nout):
    raise AssertionError("replaced below")


def _make_strcmp(fold, n_arg):
    def f(it, a, nout):
        n = intval(a[2]) if n_arg else None

        def eq(x, y):
            if not isinstance(x, Char) or not isinstance(y, Char):
                return False
            s1, s2 = x.s, y.s
            if fold:
                s1, s2 = s1.lower(), s2.lower()
            if n is not None:
                return len(s1) >= n and len(s2) >= n and s1[:n] == s2[:n]
            return s1 == s2
        x, y = a[0], a[1]
        if isinstance(x, Cell) or isinstance(y, Cell):
            c = x if isinstance(x, Cell) else y
            other = y if isinstance(x, Cell) else x
            out = np.zeros(c.a.shape, dtype=bool)
            for k in range(c.a.size):
                o = other.a.flat[k] if isinstance(other, Cell) else other
                out.flat[k] = eq(c.a.flat[k], o)
            return out
        return np.array([[eq(x, y)]])
    return f


BUILTINS["strcmp"] = _make_strcmp(False, False)
BUILTINS["strcmpi"] = _make_strcmp(True, False)
BUILTINS["strncmp"] = _make_strcmp(False, True)
BUILTINS["strncmpi"] = _make_strcmp(True, True)


@bi("strfind")
def _strfind(it, a, nout):
    s, pat = text(a[0]), text(a[1])
    pos = [k + 1.0 for k in range(len(s) - len(pat) + 1) if pat and s[k:k + len(pat)] == pat]
    return np.array([pos]) if pos else np.zeros((1, 0))


@bi("contains", "startsWith", "endsWith")
def _contains(it, a, nout):
    raise AssertionError("replaced below")


def _make_text_test(kind):
    def f(it, a, nout):
        pats = [text(x) for x in a[1].a.reshape(-1)] if isinstance(a[1], Cell) else [text(a[1])]
        fold = len(a) > 3 and is_true(a[3])

        def test(s):
            if fold:
                s = s.lower()
            ps = [p.lower() for p in pats] if fold else pats
            if kind == "contains":
                return any(p in s for p in ps)
            if kind == "startsWith":
                return any(s.startswith(p) for p in ps)
            return any(s.endswith(p) for p in ps)
        v = a[0]
        if isinstance(v, Cell):
            return np.vectorize(lambda x: test(text(x)), otypes=[bool])(v.a)
        return np.array([[test(text(v))]])
    return f


for _k in ("contains", "startsWith", "endsWith"):
    BUILTINS[_k] = _make_text_test(_k)


def py_regex(pat):
    return re.sub(r"\(\?<([A-Za-z]\w*)>", r"(?P<\1>", pat)


@bi("regexprep")
def _regexprep(it, a, nout):
    pat, rep = py_regex(text(a[1])), text(a[2])
    rep = re.sub(r"\$(\d)", r"\\\1", rep)
    flags = re.I if any(isinstance(x, Char) and x.s == "ignorecase" for x in a[3:]) else 0
    once = any(isinstance(x, Char) and x.s == "once" for x in a[3:])
    return map_text(lambda s: re.sub(pat, rep, s, count=1 if once else 0, flags=flags), a[0])


@bi("regexp", "regexpi")
def _regexp(it, a, nout):
    s, pat = text(a[0]), py_regex(text(a[1]))
    opts = [x.s for x in a[2:] if isinstance(x, Char)]
    once = "once" in opts
    flags = re.I if "ignorecase" in opts else 0
    matches = list(re.finditer(pat, s, flags))
    if once:
        matches = matches[:1]

    def value(kind):
        if kind == "match":
            if once:
                return Char(matches[0].group(0)) if matches else Char("")
            return Cell.of([Char(m.group(0)) for m in matches])
        if kind == "tokens":
            def toks(m):
                g = m.groups() or (m.group(0),)
                return Cell.of([Char(x or "") for x in g])
            if once:
                return toks(matches[0]) if matches else Cell(np.empty((0, 0), dtype=object))
            return Cell.of([toks(m) for m in matches])
        if kind == "split":
            return Cell.of([Char(x) for x in re.split(pat, s, flags=flags)])
        if kind == "names":
            return Struct({k: Char(v or "") for k, v in (matches[0].groupdict() if matches else {}).items()})
        if kind == "start":
            return np.array([[m.start() + 1.0 for m in matches]]) if matches else np.zeros((1, 0))
        if kind == "end":
            return np.array([[float(m.end()) for m in matches]]) if matches else np.zeros((1, 0))
    kinds = [o for o in opts if o in ("match", "tokens", "split", "names", "start", "end")] or ["start", "end", "tokens", "match"]
    vals = [value(k) for k in kinds]
    return tuple(vals[:max(nout, 1)]) if nout > 1 else vals[0]


@bi("isspace")
def _isspace(it, a, nout):
    return np.array([[c.isspace() for c in text(a[0])]], dtype=bool).reshape(1, -1)


@bi("isletter")
def _isletter(it, a, nout):
    return np.array([[c.isalpha() for c in text(a[0])]], dtype=bool).reshape(1, -1)


@bi("dec2bin")
def _dec2bin(it, a, nout):
    n = intval(a[0])
    w = intval(a[1]) if len(a) > 1 else 0
    return Char(format(n, "b").zfill(w))


@bi("bin2dec")
def _bin2dec(it, a, nout):
    return mat(float(int(text(a[0]).replace(" ", ""), 2)))


@bi("dec2hex")
def _dec2hex(it, a, nout):
    return Char(format(intval(a[0]), "X"))


@bi("hex2dec")
def _hex2dec(it, a, nout):
    return mat(float(int(text(a[0]), 16)))


# ---- cells and structs

@bi("cell")
def _cell(it, a, nout):
    m, n = size_args(a)
    out = np.empty((m, n), dtype=object)
    for k in range(out.size):
        out.flat[k] = empty()
    return Cell(out)


@bi("num2cell")
def _num2cell(it, a, nout):
    A = mat(a[0])
    out = np.empty(A.shape, dtype=object)
    for k in range(A.size):
        out.flat[k] = A.flat[k:k + 1].reshape(1, 1).copy()
    return Cell(out)


@bi("cell2mat")
def _cell2mat(it, a, nout):
    c = a[0]
    if not isinstance(c, Cell):
        raise MError("cell2mat takes a cell array.")
    return concat([list(row) for row in c.a])


@bi("cellfun", "arrayfun")
def _cellfun(it, a, nout):
    raise AssertionError("replaced below")


def _make_map(over_cells):
    def f(it, a, nout):
        need(a, 2)
        fn = a[0]
        uniform = True
        inputs = list(a[1:])
        for k in range(len(inputs) - 1):
            if isinstance(inputs[k], Char) and inputs[k].s in ("UniformOutput", "uniformoutput"):
                uniform = is_true(inputs[k + 1])
                inputs = inputs[:k] + inputs[k + 2:]
                break
        if isinstance(fn, Char):
            name = fn.s
            fn = Func(name={"prodofsize": "numel"}.get(name, name))
        if over_cells:
            arrays = []
            for v in inputs:
                if not isinstance(v, Cell):
                    raise MError("cellfun takes cell arrays: for numbers use arrayfun.")
                arrays.append(v.a)
        else:
            arrays = []
            for v in inputs:
                if isinstance(v, Cell):
                    arrays.append(v.a)
                elif isinstance(v, Char):
                    arrays.append(np.array([[Char(c)] for c in v.s], dtype=object).reshape(1, -1))
                elif isinstance(v, Struct):
                    arrays.append(np.array([[v]], dtype=object))
                else:
                    A = mat(v)
                    obj = np.empty(A.shape, dtype=object)
                    for k in range(A.size):
                        obj.flat[k] = A.flat[k:k + 1].reshape(1, 1)
                    arrays.append(obj)
        shape = arrays[0].shape
        n = arrays[0].size
        outs = max(nout, 1)
        results = [[] for _ in range(outs)]
        for k in range(n):
            args = [arr.flat[k] if arr.size > 1 else arr.flat[0] for arr in arrays]
            r = it.call_func(fn, args, outs)
            vals = list(r) if isinstance(r, tuple) else [r]
            for j in range(outs):
                results[j].append(vals[j] if j < len(vals) else None)
        final = []
        for vals in results:
            if uniform:
                arr = np.zeros(shape, dtype=float)
                is_bool = True
                for k, v in enumerate(vals):
                    if v is None or isinstance(v, (Cell, Struct, Func)) or mat(v).size != 1:
                        raise MError("Non-scalar values must be returned with 'UniformOutput', false.")
                    m = mat(v)
                    is_bool = is_bool and m.dtype == bool
                    arr.flat[k] = np.real(m.flat[0]) if m.dtype.kind != "c" else m.flat[0]
                final.append(arr.astype(bool) if is_bool and n else arr)
            else:
                obj = np.empty(shape, dtype=object)
                for k, v in enumerate(vals):
                    obj.flat[k] = v if v is not None else empty()
                final.append(Cell(obj))
        return tuple(final) if nout > 1 else final[0]
    return f


BUILTINS["cellfun"] = _make_map(True)
BUILTINS["arrayfun"] = _make_map(False)


@bi("struct")
def _struct(it, a, nout):
    if len(a) % 2:
        raise MError("struct takes field names and values in pairs.")
    f = {}
    for k in range(0, len(a), 2):
        v = a[k + 1]
        if isinstance(v, Cell):
            if v.a.size == 1:
                v = v.a.flat[0]
            elif v.a.size == 0:
                v = empty()
            else:
                raise MError("Arrays of structs are not available here: use a cell array of structs.", unsupported=True)
        f[text(a[k])] = v
    return Struct(f)


@bi("fieldnames")
def _fieldnames(it, a, nout):
    if not isinstance(a[0], Struct):
        raise MError("fieldnames takes a struct.")
    return Cell.of([Char(k) for k in a[0].f], row=False)


@bi("isfield")
def _isfield(it, a, nout):
    s = a[0]
    if isinstance(a[1], Cell):
        return np.vectorize(lambda x: isinstance(s, Struct) and text(x) in s.f, otypes=[bool])(a[1].a)
    return np.array([[isinstance(s, Struct) and text(a[1]) in s.f]])


@bi("rmfield")
def _rmfield(it, a, nout):
    s = Struct(a[0].f)
    names = [text(x) for x in a[1].a.reshape(-1)] if isinstance(a[1], Cell) else [text(a[1])]
    for n in names:
        if n not in s.f:
            raise MError(f"A field named '{n}' doesn't exist.")
        del s.f[n]
    return s


@bi("getfield")
def _getfield(it, a, nout):
    return it.get_field(a[0], text(a[1]))


@bi("setfield")
def _setfield(it, a, nout):
    s = Struct(a[0].f if isinstance(a[0], Struct) else {})
    s.f[text(a[1])] = a[2]
    return s


@bi("isequal")
def _isequal(it, a, nout):
    need(a, 2)
    return np.array([[all(same(a[0], b) for b in a[1:])]])


def same(x, y):
    if isinstance(x, Cell) or isinstance(y, Cell):
        return isinstance(x, Cell) and isinstance(y, Cell) and x.a.shape == y.a.shape and \
            all(same(p, q) for p, q in zip(x.a.reshape(-1), y.a.reshape(-1)))
    if isinstance(x, Struct) or isinstance(y, Struct):
        return isinstance(x, Struct) and isinstance(y, Struct) and x.f.keys() == y.f.keys() and \
            all(same(x.f[k], y.f[k]) for k in x.f)
    if isinstance(x, Func) or isinstance(y, Func):
        return x is y
    if isinstance(x, Char) and isinstance(y, Char):
        return x.s == y.s
    A, B = mat(x), mat(y)
    return A.shape == B.shape and bool(np.all(A == B))


@bi("ismember")
def _ismember(it, a, nout):
    x, S = a[0], a[1]
    if isinstance(S, Cell):
        names = [text(v) for v in S.a.reshape(-1, order="F")]
        if isinstance(x, Cell):
            tf = np.vectorize(lambda v: text(v) in names, otypes=[bool])(x.a)
            loc = np.vectorize(lambda v: names.index(text(v)) + 1.0 if text(v) in names else 0.0)(x.a)
        else:
            tf = np.array([[text(x) in names]])
            loc = mat(names.index(text(x)) + 1.0 if text(x) in names else 0.0)
        return (tf, loc) if nout > 1 else tf
    A, B = num(x), num(S).reshape(-1, order="F")
    tf = np.isin(A, B)
    if nout > 1:
        loc = np.zeros(A.shape)
        for k in range(A.size):
            hits = np.nonzero(B == A.flat[k])[0]
            loc.flat[k] = hits[0] + 1.0 if hits.size else 0.0
        return tf, loc
    return tf


@bi("intersect", "union", "setdiff")
def _sets(it, a, nout):
    raise AssertionError("replaced below")


def _make_set(kind):
    def f(it, a, nout):
        if isinstance(a[0], Cell) or isinstance(a[1], Cell):
            A = [text(v) for v in a[0].a.reshape(-1)] if isinstance(a[0], Cell) else [text(a[0])]
            B = [text(v) for v in a[1].a.reshape(-1)] if isinstance(a[1], Cell) else [text(a[1])]
            r = sorted(set(A) & set(B) if kind == "intersect" else set(A) | set(B) if kind == "union" else set(A) - set(B))
            return Cell.of([Char(s) for s in r])
        A, B = num(a[0]).reshape(-1), num(a[1]).reshape(-1)
        r = {"intersect": np.intersect1d, "union": np.union1d, "setdiff": np.setdiff1d}[kind](A, B)
        return r.reshape(1, -1)
    return f


for _k in ("intersect", "union", "setdiff"):
    BUILTINS[_k] = _make_set(_k)


# ---- errors, functions, time

@bi("error")
def _error(it, a, nout):
    need(a, 1)
    if isinstance(a[0], Struct):
        raise MError(text(a[0].f.get("message", Char(""))), text(a[0].f.get("identifier", Char(""))))
    first = text(a[0])
    if len(a) > 1 and re.fullmatch(r"[A-Za-z][\w-]*(:[\w-]+)+", first):
        raise MError(mformat(text(a[1]), a[2:]), first)
    raise MError(mformat(first, a[1:]) if len(a) > 1 else first)


@bi("warning")
def _warning(it, a, nout):
    if not a:
        return None
    first = text(a[0])
    if first in ("off", "on", "query", "error"):
        return None
    if len(a) > 1 and re.fullmatch(r"[A-Za-z][\w-]*(:[\w-]+)+", first):
        msg = mformat(text(a[1]), a[2:])
    else:
        msg = mformat(first, a[1:]) if len(a) > 1 else first
    it.write(f"Warning: {msg}\n")
    return None


@bi("assert")
def _assert(it, a, nout):
    need(a, 1)
    ok = is_true(a[0]) if not is_empty(a[0]) else False
    if not ok:
        if len(a) > 1:
            first = text(a[1])
            if len(a) > 2 and re.fullmatch(r"[A-Za-z][\w-]*(:[\w-]+)+", first):
                raise MError(mformat(text(a[2]), a[3:]), first)
            raise MError(mformat(first, a[2:]) if len(a) > 2 else first)
        raise MError("Assertion failed.")
    return None


@bi("rethrow", "throw")
def _rethrow(it, a, nout):
    s = a[0]
    raise MError(text(s.f.get("message", Char(""))) if isinstance(s, Struct) else text(s))


@bi("MException")
def _mexception(it, a, nout):
    return Struct({"identifier": Char(text(a[0])), "message": Char(mformat(text(a[1]), a[2:])), "stack": Struct()})


@bi("getReport")
def _getreport(it, a, nout):
    s = a[0]
    return s.f.get("message", Char("")) if isinstance(s, Struct) else Char("")


@bi("feval")
def _feval(it, a, nout):
    f = a[0]
    if isinstance(f, Char):
        return it.call(f.s, list(a[1:]), nout)
    return it.call_func(f, list(a[1:]), nout)


@bi("func2str")
def _func2str(it, a, nout):
    f = a[0]
    return Char(f.text if f.body is not None else f.name)


@bi("str2func")
def _str2func(it, a, nout):
    s = text(a[0]).strip()
    if s.startswith("@"):
        sub = Parser(s)
        e = sub.expr()
        return it.value(e, {})
    return Func(name=s, text="@" + s)


@bi("deal")
def _deal(it, a, nout):
    if len(a) == 1:
        return tuple(a[0] for _ in range(max(nout, 1))) if nout > 1 else a[0]
    if nout > 1 and len(a) != nout:
        raise MError("The number of outputs should match the number of inputs.")
    return tuple(a) if nout > 1 else a[0]


@bi("nargin", "nargout")
def _nargs(it, a, nout):
    raise MError("nargin and nargout can be used only inside a function.")


@bi("exist")
def _exist(it, a, nout):
    name = text(a[0])
    if name in it.cur_ws:
        return mat(1.0)
    if name in it.funcs:
        return mat(2.0)
    if name in BUILTINS:
        return mat(5.0)
    return mat(0.0)


@bi("isvarname")
def _isvarname(it, a, nout):
    return np.array([[bool(re.fullmatch(r"[A-Za-z]\w{0,62}", text(a[0])))]])


@bi("tic")
def _tic(it, a, nout):
    it.tic = time.time()
    return mat(it.tic) if nout else None


@bi("toc")
def _toc(it, a, nout):
    t = time.time() - (float(scalar(a[0])) if a else it.tic)
    if nout:
        return mat(t)
    it.write(f"Elapsed time is {t:.6f} seconds.\n")
    return None


@bi("pause", "beep", "drawnow", "shg", "clc", "commandwindow", "more", "pkg", "format_compact")
def _noop(it, a, nout):
    return None


@bi("now")
def _now(it, a, nout):
    return mat(time.time() / 86400 + 719529)


@bi("clock")
def _clock(it, a, nout):
    t = time.localtime()
    return np.array([[t.tm_year, t.tm_mon, t.tm_mday, t.tm_hour, t.tm_min, t.tm_sec]], dtype=float)


for _name, _why in {
    "input": "Put the value in the code instead of asking for it.",
    "keyboard": "", "inputdlg": "Put the value in the code instead of asking for it.",
    "load": "Reading files is not possible in the browser: put the data in the code.",
    "save": "Saving files is not possible in the browser.",
    "fopen": "Files are not available in the browser.", "fclose": "", "fgetl": "", "fscanf": "", "fread": "",
    "readtable": "Reading files is not possible in the browser: put the data in the code.",
    "readmatrix": "Reading files is not possible in the browser: put the data in the code.",
    "csvread": "", "xlsread": "", "dlmread": "", "audioread": "", "imread": "", "importdata": "",
    "sound": "Sound cannot be played from here.", "soundsc": "Sound cannot be played from here.",
    "audioplayer": "", "butter": "Design the filter with fir1, or run the code in MATLAB.",
    "cheby1": "", "cheby2": "", "ellip": "", "filtfilt": "", "spectrogram": "", "pwelch": "", "resample": "",
    "decimate": "", "firpm": "", "designfilt": "", "fdesign": "", "bilinear": "", "impinvar": "", "tf": "",
    "bode": "", "step": "", "lsim": "", "ss": "", "ode45": "Write the steps of the method in a loop (e.g. Euler or RK4).",
    "ode23": "", "fzero": "", "fminsearch": "", "fminunc": "", "integral": "Use trapz on sampled values.",
    "quad": "", "syms": "Symbolic maths is not available here.", "sym": "", "solve": "", "diff_sym": "",
    "containers": "Use a struct with dynamic fields instead: s.(key) = value.", "table": "", "timetable": "",
    "datetime": "", "datestr": "", "uifigure": "", "uicontrol": "", "parpool": "", "gpuArray": "",
    "classdef": "", "evalin": "", "assignin": "", "eval": "Write the code out instead of building it as text.",
    "expm": "", "lu": "", "fitlm": "", "fitcknn": "", "trainNetwork": "", "kmeans": "",
}.items():
    UNSUPPORTED[_name] = _why


# ---- signal processing

def as_vector(v):
    A = num(v)
    return A.reshape(-1), (A.shape[1] == 1 and A.shape[0] != 1)


def shaped(x, column):
    return x.reshape(-1, 1) if column else x.reshape(1, -1)


@bi("fft", "ifft")
def _fft(it, a, nout):
    raise AssertionError("replaced below")


def _make_fft(inverse):
    def f(it, a, nout):
        A = num(a[0])
        n = intval(a[1]) if len(a) > 1 and not is_empty(a[1]) else None
        ax = intval(a[2]) - 1 if len(a) > 2 else first_axis(A)
        fn = np.fft.ifft if inverse else np.fft.fft
        r = fn(A, n=n, axis=ax)
        if inverse and len(a) > 1 and isinstance(a[-1], Char) and a[-1].s == "symmetric":
            r = r.real
        return tidy(r)
    return f


BUILTINS["fft"] = _make_fft(False)
BUILTINS["ifft"] = _make_fft(True)


@bi("fftshift")
def _fftshift(it, a, nout):
    A = mat(a[0])
    return np.fft.fftshift(A, axes=first_axis(A) if min(A.shape) == 1 else None)


@bi("ifftshift")
def _ifftshift(it, a, nout):
    A = mat(a[0])
    return np.fft.ifftshift(A, axes=first_axis(A) if min(A.shape) == 1 else None)


@bi("conv")
def _conv(it, a, nout):
    u, ucol = as_vector(a[0])
    v, _ = as_vector(a[1])
    r = np.convolve(u, v)
    shape = text(a[2]) if len(a) > 2 else "full"
    if shape == "same":
        start = v.size // 2
        r = r[start:start + u.size]
    elif shape == "valid":
        r = r[v.size - 1:u.size] if u.size >= v.size else np.zeros(0)
    return tidy(shaped(r, ucol))


@bi("deconv")
def _deconv(it, a, nout):
    b, col = as_vector(a[0])
    d, _ = as_vector(a[1])
    q, r = np.polydiv(b, d)
    rem = b - np.convolve(d, q) if q.size else b
    q, rem = shaped(q, col), shaped(rem, col)
    return (q, rem) if nout > 1 else q


@bi("filter")
def _filter(it, a, nout):
    b, _ = as_vector(a[0])
    av, _ = as_vector(a[1])
    x, col = as_vector(a[2])
    if av[0] == 0:
        raise MError("The first coefficient of a must not be zero.")
    b, av = b / av[0], av / av[0]
    if av.size == 1:
        y = np.convolve(x, b)[:x.size]
    else:
        n = max(b.size, av.size)
        b = np.concatenate([b, np.zeros(n - b.size)])
        av = np.concatenate([av, np.zeros(n - av.size)])
        y = np.zeros(x.size, dtype=complex if (x.dtype.kind == "c" or b.dtype.kind == "c") else float)
        z = np.zeros(n, dtype=y.dtype)                       # transposed direct form II
        for k in range(x.size):
            y[k] = b[0] * x[k] + z[0]
            z[:-1] = b[1:] * x[k] + z[1:] - av[1:] * y[k]
    return tidy(shaped(y, col))


@bi("freqz")
def _freqz(it, a, nout):
    b, _ = as_vector(a[0])
    av = as_vector(a[1])[0] if len(a) > 1 and not is_empty(a[1]) else np.array([1.0])
    n, fs, w = 512, None, None
    if len(a) > 2:
        third = num(a[2]).reshape(-1)
        if third.size == 1:
            n = int(third[0])
        else:
            w = third
    if len(a) > 3 and not isinstance(a[3], Char):
        fs = float(scalar(a[3]))
        if w is not None:
            w = 2 * np.pi * w / fs
    if w is None:
        w = np.pi * np.arange(n) / n
    E = np.exp(-1j * np.outer(np.arange(max(b.size, av.size)), w))
    H = (b @ E[:b.size]) / (av @ E[:av.size])
    x = w * fs / (2 * np.pi) if fs else w
    if nout == 0:
        it.plot.freqz(x, H, fs)
        return None
    return (H.reshape(-1, 1), x.reshape(-1, 1)) if nout > 1 else H.reshape(-1, 1)


@bi("impz")
def _impz(it, a, nout):
    b, _ = as_vector(a[0])
    av = as_vector(a[1])[0] if len(a) > 1 else np.array([1.0])
    n = intval(a[2]) if len(a) > 2 else max(b.size, 32)
    x = np.zeros(n)
    x[0] = 1
    h = _filter(it, [b, av, x], 1).reshape(-1, 1)
    if nout == 0:
        it.plot.call("stem", [np.arange(n, dtype=float).reshape(1, -1), h.T])
        return None
    return (h, np.arange(n, dtype=float).reshape(-1, 1)) if nout > 1 else h


def _window(fn):
    def f(it, a, nout):
        n = intval(a[0])
        if n <= 0:
            return np.zeros((0, 1))
        if n == 1:
            return np.ones((1, 1))
        return np.asarray(fn(n, a[1:]), dtype=float).reshape(-1, 1)
    return f


BUILTINS["hamming"] = _window(lambda n, r: 0.54 - 0.46 * np.cos(2 * np.pi * np.arange(n) / (n - 1)))
BUILTINS["hann"] = _window(lambda n, r: 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(n) / (n - 1)))
BUILTINS["hanning"] = _window(lambda n, r: 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(1, n + 1) / (n + 1)))
BUILTINS["blackman"] = _window(lambda n, r: 0.42 - 0.5 * np.cos(2 * np.pi * np.arange(n) / (n - 1))
                               + 0.08 * np.cos(4 * np.pi * np.arange(n) / (n - 1)))
BUILTINS["rectwin"] = _window(lambda n, r: np.ones(n))
BUILTINS["boxcar"] = BUILTINS["rectwin"]
BUILTINS["bartlett"] = _window(lambda n, r: 1 - np.abs(2 * np.arange(n) / (n - 1) - 1))
BUILTINS["triang"] = _window(lambda n, r: 1 - np.abs((2 * np.arange(1, n + 1) - n - 1) / (n + (n % 2))))
BUILTINS["kaiser"] = _window(lambda n, r: np.kaiser(n, float(scalar(r[0])) if r else 0.5))


@bi("fir1")
def _fir1(it, a, nout):
    order = intval(a[0])
    wn = np.real(num(a[1])).reshape(-1)
    kind = None
    win = None
    for v in a[2:]:
        if isinstance(v, Char):
            kind = v.s.lower()
        elif not is_empty(v):
            win = num(v).reshape(-1)
    if kind is None:
        kind = "bandpass" if wn.size == 2 else "low"
    kind = {"high": "high", "low": "low", "bandpass": "bandpass", "stop": "stop", "bandstop": "stop"}.get(kind, kind)
    n = order + 1
    if kind in ("high", "stop") and order % 2:
        order += 1
        n += 1
        it.write("Warning: For highpass and bandstop filters the order must be even: it was increased by 1.\n")
    m = np.arange(n) - order / 2

    def lowpass(fc):
        return fc * np.sinc(fc * m)
    delta = (m == 0).astype(float)
    if kind == "low":
        h = lowpass(wn[0])
    elif kind == "high":
        h = delta - lowpass(wn[0])
    elif kind == "bandpass":
        h = lowpass(wn[1]) - lowpass(wn[0])
    elif kind == "stop":
        h = delta - (lowpass(wn[1]) - lowpass(wn[0]))
    else:
        raise MError(f"fir1 filter type '{kind}' is not known.")
    w = win if win is not None else 0.54 - 0.46 * np.cos(2 * np.pi * np.arange(n) / (n - 1))
    if w.size != n:
        raise MError(f"The window must have {n} points (the order plus one).")
    h = h * w
    k = np.arange(n)
    if kind in ("low", "stop"):
        h = h / np.sum(h)
    elif kind == "high":
        h = h / np.abs(np.sum(h * (-1.0) ** k))
    else:
        f0 = (wn[0] + wn[1]) / 2
        h = h / np.abs(np.sum(h * np.exp(-1j * np.pi * f0 * k)))
    return h.reshape(1, -1)


@bi("sinc")
def _sinc(it, a, nout):
    return np.sinc(num(a[0]))


@bi("upsample")
def _upsample(it, a, nout):
    x, col = as_vector(a[0])
    L = intval(a[1])
    y = np.zeros(x.size * L, dtype=x.dtype)
    y[::L] = x
    return shaped(y, col)


@bi("downsample")
def _downsample(it, a, nout):
    x, col = as_vector(a[0])
    M = intval(a[1])
    return shaped(x[::M].copy(), col)


@bi("xcorr")
def _xcorr(it, a, nout):
    x, col = as_vector(a[0])
    y = as_vector(a[1])[0] if len(a) > 1 and not isinstance(a[1], Char) else x
    n = max(x.size, y.size)
    x = np.concatenate([x, np.zeros(n - x.size)])
    y = np.concatenate([y, np.zeros(n - y.size)])
    r = np.correlate(x, y, mode="full")
    lags = np.arange(-(n - 1), n, dtype=float)
    r, lags = shaped(tidy(r), col), lags.reshape(1, -1) if not col else lags.reshape(-1, 1)
    return (r, lags) if nout > 1 else r


@bi("zplane")
def _zplane(it, a, nout):
    A, B = num(a[0]), num(a[1]) if len(a) > 1 else np.ones((1, 1))
    if A.shape[1] == 1 and A.shape[0] > 1 or (B.shape[1] == 1 and B.shape[0] > 1):
        z, p = A.reshape(-1), B.reshape(-1)
    else:
        z = np.roots(A.reshape(-1)) if A.size > 1 else np.zeros(0)
        p = np.roots(B.reshape(-1)) if B.size > 1 else np.zeros(0)
        nz, np_ = A.size - 1, B.size - 1
        if np_ < nz:
            p = np.concatenate([p, np.zeros(nz - np_)])
        elif nz < np_:
            z = np.concatenate([z, np.zeros(np_ - nz)])
    it.plot.zplane(z, p)
    return None


# ---------------------------------------------------------------- plotting (matplotlib)

GREEK = {"alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "zeta": "ζ", "eta": "η",
         "theta": "θ", "iota": "ι", "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ", "pi": "π",
         "rho": "ρ", "sigma": "σ", "tau": "τ", "upsilon": "υ", "phi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω",
         "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π", "Sigma": "Σ",
         "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω", "infty": "∞", "pm": "±", "leq": "≤", "geq": "≥", "neq": "≠",
         "cdot": "·", "times": "×", "circ": "°", "approx": "≈", "rightarrow": "→", "leftarrow": "←", "partial": "∂"}
LOCATIONS = {"best": "best", "northeast": "upper right", "northwest": "upper left", "southeast": "lower right",
             "southwest": "lower left", "north": "upper center", "south": "lower center", "east": "center right",
             "west": "center left", "northeastoutside": "upper left", "eastoutside": "center left"}
FMT_RE_PLOT = re.compile(r"^(?:--|-\.|-|:|[rgbcmykw]|[o+*.xsd^v<>ph]|square|diamond)+$")
PLOT_PROPS = {"linewidth": "linewidth", "color": "color", "markersize": "markersize", "displayname": "label",
              "markerfacecolor": "markerfacecolor", "markeredgecolor": "markeredgecolor", "linestyle": "linestyle",
              "marker": "marker"}


def tex(s, interpreter="tex"):
    if interpreter == "latex":
        return s if "$" in s else f"${s}$"
    s = re.sub(r"\\([A-Za-z]+)", lambda m: GREEK.get(m.group(1), m.group(0)), s)
    s = re.sub(r"\^\{([^}]*)\}", lambda m: "".join(SUPER.get(c, c) for c in m.group(1)), s)
    s = re.sub(r"\^([0-9n+\-])", lambda m: SUPER.get(m.group(1), m.group(0)), s)
    s = re.sub(r"_\{([^}]*)\}", lambda m: "".join(SUB.get(c, c) for c in m.group(1)), s)
    s = re.sub(r"_([0-9a-z])", lambda m: SUB.get(m.group(1), m.group(0)), s)
    return s


SUPER = dict(zip("0123456789+-n()", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻ⁿ⁽⁾"))
SUB = dict(zip("0123456789+-aeoxnkmst", "₀₁₂₃₄₅₆₇₈₉₊₋ₐₑₒₓₙₖₘₛₜ"))


def color_of(v):
    if isinstance(v, Char):
        names = {"red": "r", "green": "g", "blue": "b", "black": "k", "white": "w", "cyan": "c", "magenta": "m",
                 "yellow": "y", "none": "none", "auto": None}
        return names.get(v.s.lower(), v.s)
    A = np.real(num(v)).reshape(-1)
    return tuple(float(x) for x in A[:3])


class Plotter:
    def __init__(self, it):
        self.it = it
        self.plt = None
        self.held = set()
        self.last_image = None
        self.interp = "tex"

    def mpl(self):
        if self.plt is None:
            try:
                import matplotlib
                matplotlib.use("Agg")
                import matplotlib.pyplot as plt
            except ImportError:
                raise MError("Plotting needs matplotlib, which could not be loaded.", unsupported=True)
            plt.rcParams.update({"figure.figsize": (6.4, 4.2), "axes.grid": False, "font.size": 10.5,
                                 "axes.prop_cycle": plt.cycler(color=["#0072BD", "#D95319", "#EDB120", "#7E2F8E",
                                                                      "#77AC30", "#4DBEEE", "#A2142F"])})
            self.plt = plt
        return self.plt

    def figure(self):
        plt = self.mpl()
        if not plt.get_fignums():
            plt.figure()
        return plt.gcf()

    def ax(self, fresh=True):
        self.figure()
        ax = self.plt.gca()
        if fresh and id(ax) not in self.held:
            ax.cla()
        return ax

    def close_all(self):
        if self.plt is not None:
            self.plt.close("all")
        self.held.clear()

    def images(self):
        if self.plt is None:
            return []
        out = []
        for n in self.plt.get_fignums()[:6]:
            fig = self.plt.figure(n)
            if not any(ax.has_data() or ax.get_title() or ax.texts for ax in fig.axes):
                continue
            buf = io.BytesIO()
            fig.savefig(buf, format="png", dpi=110, bbox_inches="tight")
            out.append(base64.b64encode(buf.getvalue()).decode())
        self.plt.close("all")
        return out

    # ---- MATLAB's plotting calls
    def call(self, name, a, nout=0):
        return getattr(self, "f_" + name)(a, nout)

    def series(self, a):
        """plot's arguments: (x, y, fmt) groups, then name-value pairs."""
        out, props, k = [], {}, 0
        while k < len(a):
            v = a[k]
            if isinstance(v, Char):
                if FMT_RE_PLOT.match(v.s) and out and out[-1][2] is None:
                    out[-1] = (out[-1][0], out[-1][1], v.s)
                    k += 1
                    continue
                key = v.s.lower()
                if k + 1 < len(a):
                    if key in PLOT_PROPS:
                        val = a[k + 1]
                        props[PLOT_PROPS[key]] = color_of(val) if "color" in key else \
                            (text(val) if isinstance(val, Char) else float(scalar(val)))
                    elif key == "interpreter":
                        self.interp = text(a[k + 1]).lower()
                k += 2
                continue
            if isinstance(v, (Cell, Struct, Func)):
                raise MError(f"plot does not take a {cls(v)}.")
            if k + 1 < len(a) and not isinstance(a[k + 1], Char):
                out.append((num(v), num(a[k + 1]), None))
                k += 2
            else:
                out.append((None, num(v), None))
                k += 1
        return out, props

    def xy(self, x, y):
        if x is None:
            if y.dtype.kind == "c":
                return np.real(y).reshape(-1), np.imag(y).reshape(-1)
            if min(y.shape) == 1:
                return np.arange(1, y.size + 1), np.real(y).reshape(-1)
            return np.arange(1, y.shape[0] + 1), np.real(y)
        x, y = np.real(x), np.real(y)
        if min(x.shape) == 1 and min(y.shape) == 1:
            if x.size != y.size:
                raise MError(f"Vectors must be the same length (x has {x.size} elements, y {y.size}).")
            return x.reshape(-1), y.reshape(-1)
        if min(x.shape) == 1:
            x = x.reshape(-1)
            if y.shape[0] != x.size and y.shape[1] == x.size:
                y = y.T
            return x, y
        return x, y

    def lines(self, a, kind="plot"):
        ax = self.ax()
        groups, props = self.series(a)
        handles = []
        for x, y, fmt in groups:
            X, Y = self.xy(x, y)
            fmt = (fmt or "").replace("square", "s").replace("diamond", "d")
            args = (X, Y, fmt) if fmt else (X, Y)
            handles += ax.plot(*args, **props)
        if kind == "semilogy":
            ax.set_yscale("log")
        elif kind == "semilogx":
            ax.set_xscale("log")
        elif kind == "loglog":
            ax.set_xscale("log")
            ax.set_yscale("log")
        return handles

    def f_plot(self, a, n):
        self.lines(a)
        return Handle("line") if n else None

    def f_semilogy(self, a, n):
        self.lines(a, "semilogy")

    def f_semilogx(self, a, n):
        self.lines(a, "semilogx")

    def f_loglog(self, a, n):
        self.lines(a, "loglog")

    def f_line(self, a, n):
        ax = self.ax(fresh=False)
        groups, props = self.series(a)
        for x, y, fmt in groups:
            ax.plot(*self.xy(x, y), **props)

    def f_stem(self, a, n):
        ax = self.ax()
        filled = any(isinstance(v, Char) and v.s == "filled" for v in a)
        groups, props = self.series([v for v in a if not (isinstance(v, Char) and v.s == "filled")])
        for x, y, fmt in groups:
            X, Y = self.xy(x, y)
            color = props.get("color")
            if fmt:
                m = re.search(r"[rgbcmykw]", fmt)
                color = color or (m.group(0) if m else None)
            ml, sl, bl = ax.stem(X, Y, basefmt="k-")
            if color:
                ml.set_color(color)
                sl.set_color(color)
            if not filled:
                ml.set_markerfacecolor("none")
            if "label" in props:
                ml.set_label(props["label"])

    def f_stairs(self, a, n):
        ax = self.ax()
        groups, props = self.series(a)
        for x, y, fmt in groups:
            X, Y = self.xy(x, y)
            ax.step(X, Y, where="post", **props)

    def f_bar(self, a, n, horizontal=False):
        ax = self.ax()
        nums = [v for v in a if not isinstance(v, Char)]
        if len(nums) >= 2 and mat(nums[1]).size > 1:
            x, y = np.real(num(nums[0])).reshape(-1), np.real(num(nums[1]))
        else:
            y = np.real(num(nums[0]))
            x = np.arange(1, (y.shape[0] if min(y.shape) > 1 else y.size) + 1)
        if min(y.shape) == 1:
            (ax.barh if horizontal else ax.bar)(x, y.reshape(-1), 0.8)
        else:
            k = y.shape[1]
            w = 0.8 / k
            for j in range(k):
                (ax.barh if horizontal else ax.bar)(x + (j - (k - 1) / 2) * w, y[:, j], w)

    def f_barh(self, a, n):
        self.f_bar(a, n, True)

    def f_scatter(self, a, n):
        ax = self.ax()
        nums = [v for v in a if not isinstance(v, Char)]
        x, y = np.real(num(nums[0])).reshape(-1), np.real(num(nums[1])).reshape(-1)
        s = np.real(num(nums[2])).reshape(-1) if len(nums) > 2 and not is_empty(nums[2]) else 36
        c = None
        if len(nums) > 3:
            c = np.real(num(nums[3]))
            c = c.reshape(-1) if c.size == x.size else tuple(c.reshape(-1)[:3])
        filled = any(isinstance(v, Char) and v.s == "filled" for v in a)
        ax.scatter(x, y, s=s, c=c, facecolors=None if filled else "none",
                   edgecolors=None if filled else (c if c is not None and not isinstance(c, np.ndarray) else "#0072BD"))

    def f_hist(self, a, n):
        ax = self.ax()
        x = np.real(num(a[0])).reshape(-1)
        bins = 10
        if len(a) > 1 and not isinstance(a[1], Char):
            b = np.real(num(a[1])).reshape(-1)
            bins = int(b[0]) if b.size == 1 else b
        density = None
        for k in range(len(a) - 1):
            if isinstance(a[k], Char) and a[k].s.lower() == "normalization":
                density = text(a[k + 1]).lower()
        weights = None
        if density == "probability":
            weights = np.ones_like(x) / max(x.size, 1)
        ax.hist(x[np.isfinite(x)], bins=bins if isinstance(bins, int) or bins.size > 1 else 10,
                density=density == "pdf", weights=weights[np.isfinite(x)] if weights is not None else None,
                edgecolor="white")

    f_histogram = f_hist

    def f_area(self, a, n):
        ax = self.ax()
        nums = [v for v in a if not isinstance(v, Char)]
        x, y = (nums[0], nums[1]) if len(nums) > 1 else (None, nums[0])
        X, Y = self.xy(num(x) if x is not None else None, num(y))
        ax.fill_between(X, Y, alpha=0.6)

    def f_fill(self, a, n):
        ax = self.ax(fresh=False)
        x, y = np.real(num(a[0])).reshape(-1), np.real(num(a[1])).reshape(-1)
        c = color_of(a[2]) if len(a) > 2 else None
        ax.fill(x, y, color=c, alpha=0.8)

    f_patch = f_fill

    def f_errorbar(self, a, n):
        ax = self.ax()
        nums = [np.real(num(v)).reshape(-1) for v in a if not isinstance(v, Char)]
        if len(nums) == 2:
            ax.errorbar(np.arange(1, nums[0].size + 1), nums[0], yerr=nums[1], capsize=3)
        else:
            ax.errorbar(nums[0], nums[1], yerr=nums[2], capsize=3)

    def f_pie(self, a, n):
        ax = self.ax()
        ax.pie(np.real(num(a[0])).reshape(-1))

    def f_figure(self, a, n):
        plt = self.mpl()
        nums = [v for v in a if not isinstance(v, Char)]
        if nums:
            plt.figure(intval(nums[0]))
        else:
            plt.figure()
        return Handle("figure") if n else None

    def f_subplot(self, a, n):
        self.figure()
        if len(a) == 1:
            code = str(intval(a[0]))
            m, k, p = int(code[0]), int(code[1]), int(code[2])
            self.plt.subplot(m, k, p)
            return Handle("axes") if n else None
        m, k = intval(a[0]), intval(a[1])
        p = np.real(num(a[2])).reshape(-1).astype(int)
        self.plt.subplot(m, k, int(p[0]) if p.size == 1 else (int(p.min()), int(p.max())))
        return Handle("axes") if n else None

    def f_hold(self, a, n):
        self.figure()
        ax = self.plt.gca()
        state = text(a[0]).lower() if a else ("off" if id(ax) in self.held else "on")
        if state in ("on", "all"):
            self.held.add(id(ax))
        else:
            self.held.discard(id(ax))

    def f_grid(self, a, n):
        ax = self.ax(fresh=False)
        state = text(a[0]).lower() if a else "on"
        if state == "minor":
            ax.minorticks_on()
            ax.grid(True, which="both", alpha=0.3)
        else:
            ax.grid(state == "on", alpha=0.4)

    def f_box(self, a, n):
        return None

    def label(self, a):
        s = text(a[0]) if not isinstance(a[0], Cell) else "\n".join(text(x) for x in a[0].a.reshape(-1))
        interp = self.interp
        for k in range(1, len(a) - 1):
            if isinstance(a[k], Char) and a[k].s.lower() == "interpreter":
                interp = text(a[k + 1]).lower()
        return tex(s, interp)

    def f_title(self, a, n):
        self.ax(fresh=False).set_title(self.label(a))

    def f_subtitle(self, a, n):
        ax = self.ax(fresh=False)
        ax.set_title(ax.get_title() + "\n" + self.label(a))

    def f_xlabel(self, a, n):
        self.ax(fresh=False).set_xlabel(self.label(a))

    def f_ylabel(self, a, n):
        self.ax(fresh=False).set_ylabel(self.label(a))

    def f_zlabel(self, a, n):
        ax = self.ax(fresh=False)
        if hasattr(ax, "set_zlabel"):
            ax.set_zlabel(self.label(a))

    def f_sgtitle(self, a, n):
        self.figure().suptitle(self.label(a))

    def f_legend(self, a, n):
        ax = self.ax(fresh=False)
        labels, loc = [], "best"
        k = 0
        while k < len(a):
            v = a[k]
            if isinstance(v, Cell):
                labels += [tex(text(x), self.interp) for x in v.a.reshape(-1)]
            elif isinstance(v, Char):
                key = v.s.lower()
                if key in ("off", "hide"):
                    if ax.get_legend():
                        ax.get_legend().remove()
                    return None
                if key in ("show", "boxoff", "boxon"):
                    k += 1
                    continue
                if key == "location" and k + 1 < len(a):
                    loc = LOCATIONS.get(text(a[k + 1]).lower(), "best")
                    k += 2
                    continue
                if key in ("interpreter", "fontsize", "orientation", "numcolumns", "autoupdate", "textcolor") and k + 1 < len(a):
                    k += 2
                    continue
                labels.append(tex(v.s, self.interp))
            k += 1
        handles = [h for h in ax.get_lines() + list(ax.collections) + list(ax.patches[:0]) if not h.get_label().startswith("_") or labels]
        if labels:
            arts = [h for h in ax.get_lines() if h.get_linestyle() != "None" or h.get_marker() not in ("None", None, "")]
            arts += [c for c in ax.collections]
            stems = [c for c in ax.containers]
            pool = (list(stems) if stems else []) + arts
            ax.legend(pool[:len(labels)] if len(pool) >= len(labels) else None, labels, loc=loc) if len(pool) >= len(labels) \
                else ax.legend(labels, loc=loc)
        else:
            ax.legend(loc=loc)
        return None

    def f_axis(self, a, n):
        ax = self.ax(fresh=False)
        for v in a:
            if isinstance(v, Char):
                key = v.s.lower()
                if key == "equal":
                    ax.set_aspect("equal", adjustable="datalim")
                elif key == "square":
                    ax.set_box_aspect(1)
                elif key == "tight":
                    ax.autoscale(enable=True, tight=True)
                elif key == "off":
                    ax.set_axis_off()
                elif key == "on":
                    ax.set_axis_on()
                elif key == "ij":
                    ax.invert_yaxis()
                elif key in ("auto", "normal", "xy", "image"):
                    if key == "image":
                        ax.set_aspect("equal")
            else:
                lim = np.real(num(v)).reshape(-1)
                if lim.size >= 4:
                    ax.set_xlim(lim[0], lim[1])
                    ax.set_ylim(lim[2], lim[3])

    def f_xlim(self, a, n):
        lim = np.real(num(a[0])).reshape(-1)
        self.ax(fresh=False).set_xlim(lim[0], lim[1])

    def f_ylim(self, a, n):
        lim = np.real(num(a[0])).reshape(-1)
        self.ax(fresh=False).set_ylim(lim[0], lim[1])

    def f_zlim(self, a, n):
        ax = self.ax(fresh=False)
        if hasattr(ax, "set_zlim"):
            lim = np.real(num(a[0])).reshape(-1)
            ax.set_zlim(lim[0], lim[1])

    def f_xticks(self, a, n):
        self.ax(fresh=False).set_xticks(np.real(num(a[0])).reshape(-1))

    def f_yticks(self, a, n):
        self.ax(fresh=False).set_yticks(np.real(num(a[0])).reshape(-1))

    def f_xticklabels(self, a, n):
        self.ax(fresh=False).set_xticklabels([text(x) for x in a[0].a.reshape(-1)] if isinstance(a[0], Cell) else [text(a[0])])

    def f_yticklabels(self, a, n):
        self.ax(fresh=False).set_yticklabels([text(x) for x in a[0].a.reshape(-1)] if isinstance(a[0], Cell) else [text(a[0])])

    def f_text(self, a, n):
        ax = self.ax(fresh=False)
        ax.text(float(np.real(scalar(a[0]))), float(np.real(scalar(a[1]))), tex(text(a[2]), self.interp))

    def f_xline(self, a, n):
        ax = self.ax(fresh=False)
        fmt = text(a[1]) if len(a) > 1 and isinstance(a[1], Char) else "--"
        for x in np.real(num(a[0])).reshape(-1):
            ax.axvline(x, linestyle="--" if "--" in fmt else ":" if ":" in fmt else "-", color="0.35", linewidth=1)

    def f_yline(self, a, n):
        ax = self.ax(fresh=False)
        fmt = text(a[1]) if len(a) > 1 and isinstance(a[1], Char) else "--"
        for y in np.real(num(a[0])).reshape(-1):
            ax.axhline(y, linestyle="--" if "--" in fmt else ":" if ":" in fmt else "-", color="0.35", linewidth=1)

    def f_imagesc(self, a, n):
        ax = self.ax()
        nums = [v for v in a if not isinstance(v, Char)]
        if len(nums) >= 3:
            x, y, C = np.real(num(nums[0])).reshape(-1), np.real(num(nums[1])).reshape(-1), np.real(num(nums[2]))
            extent = [x.min(), x.max(), y.max(), y.min()]
        else:
            C, extent = np.real(num(nums[0])), None
        self.last_image = ax.imshow(C, aspect="auto", extent=extent, cmap="viridis", interpolation="nearest")

    f_image = f_imagesc

    def f_imshow(self, a, n):
        ax = self.ax()
        C = np.real(num(a[0]))
        self.last_image = ax.imshow(C, cmap="gray")
        ax.set_axis_off()

    def f_colorbar(self, a, n):
        if self.last_image is not None:
            self.figure().colorbar(self.last_image)

    def f_colormap(self, a, n):
        name = text(a[0]).lower() if a and isinstance(a[0], Char) else "viridis"
        name = {"parula": "viridis", "default": "viridis"}.get(name, name)
        if self.last_image is not None:
            try:
                self.last_image.set_cmap(name)
            except ValueError:
                pass

    def axes3d(self):
        fig = self.figure()
        ax = self.plt.gca()
        if getattr(ax, "name", "") != "3d":
            spec = ax.get_subplotspec()
            fig.delaxes(ax)
            ax = fig.add_subplot(spec, projection="3d")
        elif id(ax) not in self.held:
            ax.cla()
        return ax

    def f_surf(self, a, n):
        ax = self.axes3d()
        X, Y, Z = (np.real(num(v)) for v in a[:3]) if len(a) >= 3 else (None, None, np.real(num(a[0])))
        if X is None:
            X, Y = np.meshgrid(np.arange(1, Z.shape[1] + 1), np.arange(1, Z.shape[0] + 1))
        ax.plot_surface(X, Y, Z, cmap="viridis", linewidth=0.2, edgecolor="k", alpha=0.95)

    def f_mesh(self, a, n):
        ax = self.axes3d()
        X, Y, Z = (np.real(num(v)) for v in a[:3])
        ax.plot_wireframe(X, Y, Z, linewidth=0.6)

    def f_plot3(self, a, n):
        ax = self.axes3d()
        x, y, z = (np.real(num(v)).reshape(-1) for v in a[:3])
        fmt = text(a[3]) if len(a) > 3 and isinstance(a[3], Char) and FMT_RE_PLOT.match(a[3].s) else ""
        ax.plot(x, y, z, fmt) if fmt else ax.plot(x, y, z)

    def f_contour(self, a, n, filled=False):
        ax = self.ax()
        nums = [np.real(num(v)) for v in a if not isinstance(v, Char)]
        if len(nums) >= 3:
            X, Y, Z = nums[:3]
            levels = int(nums[3].flat[0]) if len(nums) > 3 and nums[3].size == 1 else (nums[3].reshape(-1) if len(nums) > 3 else 10)
            (ax.contourf if filled else ax.contour)(X, Y, Z, levels)
        else:
            (ax.contourf if filled else ax.contour)(nums[0], 10)

    def f_contourf(self, a, n):
        self.f_contour(a, n, True)

    def f_quiver(self, a, n):
        ax = self.ax()
        x, y, u, v = (np.real(num(q)) for q in a[:4])
        ax.quiver(x, y, u, v)

    def f_close(self, a, n):
        if self.plt is None:
            return None
        if a and isinstance(a[0], Char) and a[0].s == "all":
            self.close_all()
        else:
            self.plt.close()
        return None

    def f_clf(self, a, n):
        if self.plt is not None:
            self.plt.clf()

    def f_cla(self, a, n):
        if self.plt is not None:
            self.plt.gca().cla()

    def f_gca(self, a, n):
        self.figure()
        return Handle("axes")

    def f_gcf(self, a, n):
        self.figure()
        return Handle("figure")

    def f_set(self, a, n):
        if not a or not isinstance(a[0], Handle):
            return None
        self.figure()
        ax = self.plt.gca()
        for k in range(1, len(a) - 1, 2):
            key = text(a[k]).lower() if isinstance(a[k], Char) else ""
            v = a[k + 1]
            if key == "fontsize":
                ax.tick_params(labelsize=float(scalar(v)))
            elif key == "xtick":
                ax.set_xticks(np.real(num(v)).reshape(-1))
            elif key == "ytick":
                ax.set_yticks(np.real(num(v)).reshape(-1))
            elif key in ("xticklabel", "yticklabel") and isinstance(v, Cell):
                (ax.set_xticklabels if key[0] == "x" else ax.set_yticklabels)([text(x) for x in v.a.reshape(-1)])
            elif key in ("xscale", "yscale"):
                (ax.set_xscale if key[0] == "x" else ax.set_yscale)(text(v))
            elif key in ("xlim", "ylim"):
                lim = np.real(num(v)).reshape(-1)
                (ax.set_xlim if key[0] == "x" else ax.set_ylim)(lim[0], lim[1])
            elif key in ("xgrid", "ygrid"):
                ax.grid(text(v) == "on", axis=key[0])
        return None

    def f_print(self, a, n):
        return None

    f_saveas = f_exportgraphics = f_drawnow = f_print

    def freqz(self, w, H, fs):
        fig = self.mpl().figure()
        x = w if fs else w / np.pi
        ax1 = fig.add_subplot(2, 1, 1)
        with np.errstate(all="ignore"):
            ax1.plot(x, 20 * np.log10(np.abs(H)))
        ax1.set_ylabel("Magnitude (dB)")
        ax1.grid(True, alpha=0.4)
        ax2 = fig.add_subplot(2, 1, 2)
        ax2.plot(x, np.unwrap(np.angle(H)) * 180 / np.pi)
        ax2.set_ylabel("Phase (degrees)")
        ax2.set_xlabel("Frequency (Hz)" if fs else "Normalized Frequency (×π rad/sample)")
        ax2.grid(True, alpha=0.4)

    def zplane(self, z, p):
        ax = self.ax()
        t = np.linspace(0, 2 * np.pi, 400)
        ax.plot(np.cos(t), np.sin(t), ":", color="0.4")
        ax.axhline(0, color="0.6", linewidth=0.8)
        ax.axvline(0, color="0.6", linewidth=0.8)
        if z.size:
            ax.plot(np.real(z), np.imag(z), "o", markerfacecolor="none", color="#0072BD", markersize=8)
        if p.size:
            ax.plot(np.real(p), np.imag(p), "x", color="#0072BD", markersize=9)
        ax.set_aspect("equal", adjustable="datalim")
        ax.set_xlabel("Real Part")
        ax.set_ylabel("Imaginary Part")


PLOT_CALLS = [n[2:] for n in dir(Plotter) if n.startswith("f_")]


def _plot_builtin(name):
    def f(it, a, nout):
        return it.plot.call(name, a, nout)
    return f


for _n in PLOT_CALLS:
    BUILTINS[_n] = _plot_builtin(_n)


# ---------------------------------------------------------------- running a page's code

def error_text(e):
    where = getattr(e, "where", None)
    if where and e.line:
        return f"Error in {where} (line {e.line}): {e.msg}\n"
    if e.line:
        return f"Error (line {e.line}): {e.msg}\n"
    return f"Error: {e.msg}\n"


def run(code, tests=()):
    """Run a script and then its checks. -> {"out", "images", "tests", "ran", "unsupported"}"""
    it = Interp()
    ran, unsupported = True, False
    try:
        it.run(code)
    except MError as e:
        ran, unsupported = False, e.unsupported
        it.write(error_text(e))
    except RecursionError:
        ran = False
        it.write("Error: Maximum recursion depth reached.\n")
    except Exception as e:                                   # a slip in this interpreter: say what, plainly
        ran = False
        it.write(f"Error: {type(e).__name__}: {e} (the browser's MATLAB could not run this)\n")
        unsupported = True
    results = None
    if tests:
        results = []
        for t in tests:
            if not ran:
                results.append({"ok": False, "msg": None})
                continue
            saved = (it.out, it.out_len)
            it.out, it.out_len = [], 0
            try:
                it.run(t)
                results.append({"ok": True, "msg": ""})
            except MError as e:
                results.append({"ok": False, "msg": e.msg})
            except Exception as e:
                results.append({"ok": False, "msg": f"{type(e).__name__}: {e}"})
            finally:
                it.out, it.out_len = saved
    try:
        images = it.plot.images()
    except Exception as e:
        images = []
        it.write(f"(the figures could not be drawn: {e})\n")
    return {"out": it.output(), "images": images, "tests": results, "ran": ran, "unsupported": unsupported}


def run_json(code, tests_json="[]"):
    """The same, for the page: JSON in, JSON out."""
    import json
    return json.dumps(run(code, json.loads(tests_json)))
