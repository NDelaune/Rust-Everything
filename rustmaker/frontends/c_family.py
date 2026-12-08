"""Parse narrow C11 and C++17 subsets without running a compiler or preprocessor."""
from dataclasses import dataclass
import re

from .. import ir
from ..diagnostics import TranslationError
from ..ir import Kind, Op

LEX = re.compile(
    r"(?P<space>[ \t\v\f\n]+)|(?P<comment>//[^\n]*|/\*[\s\S]*?\*/)|"
    r"(?P<directive>\#[^\n]*)|"
    r"""(?P<string>"(?:[^"\\\n]|\\[^\n])*")|(?P<char>'(?:[^'\\\n]|\\[^\n])*')|"""
    r"(?P<number>[0-9]+)|(?P<word>[A-Za-z_][A-Za-z0-9_]*)|"
    r"(?P<symbol>::|:=|<<|>>|\+\+|--|[+*/%=-]=|!=|<=|>=|&&|\|\||[{}()\[\]:;,.+*/%=!<>?&|-])"
)
C_HEADERS = {"stdio.h", "stdbool.h"}
CPP_HEADERS = {"iostream", "cstdio", "stdio.h"}
RESERVED = set("""
    alignas alignof and and_eq asm auto bitand bitor bool break case catch char char8_t char16_t
    char32_t class compl const const_cast consteval constexpr constinit continue co_await co_return
    co_yield decltype default delete do double dynamic_cast else enum explicit export extern false
    float for friend goto if inline int long mutable namespace new noexcept not not_eq nullptr
    operator or or_eq private protected public register reinterpret_cast requires return short signed
    sizeof static static_assert static_cast struct switch template this thread_local throw true try
    typedef typeid typename union unsigned using virtual void volatile wchar_t while xor xor_eq
    concept restrict _Alignas _Alignof _Atomic _Bool _Complex _Generic _Imaginary _Noreturn
    _Static_assert _Thread_local printf puts cout endl std
""".split())
ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "\\": "\\", '"': '"', "'": "'"}
OPS = {
    "||": (1, Op.OR), "&&": (2, Op.AND),
    "==": (3, Op.EQ), "!=": (3, Op.NE),
    "<": (4, Op.LT), "<=": (4, Op.LE), ">": (4, Op.GT), ">=": (4, Op.GE),
    "+": (5, Op.ADD), "-": (5, Op.SUB),
    "*": (6, Op.MUL), "/": (6, Op.CHECKED_TRUNC_DIV), "%": (6, Op.CHECKED_TRUNC_MOD),
}
COMPARE = {Op.EQ, Op.NE, Op.LT, Op.LE, Op.GT, Op.GE}


@dataclass(frozen=True)
class Token:
    text: str
    category: str
    line: int
    column: int


def error(t, message):
    return TranslationError(message, line=t.line, column=t.column)


def tokenize(source):
    source = source.replace("\r\n", "\n").replace("\r", "\n")
    if forbidden := re.search(r"\\[ \t]*\n|\?\?[=/\x27()!<>-]", source):
        i = forbidden.start()
        raise TranslationError("Line splicing and trigraphs are not supported.",
                               line=source.count("\n", 0, i) + 1,
                               column=i - source.rfind("\n", 0, i))
    tokens, pos, line, col = [], 0, 1, 1
    while pos < len(source):
        match = LEX.match(source, pos)
        if not match:
            raise TranslationError(f"Unsupported token starting with {source[pos]!r}.", line=line, column=col)
        raw = match.group()
        if match.lastgroup not in ("space", "comment"):
            if match.lastgroup == "directive" and source[source.rfind("\n", 0, pos)+1:pos].strip():
                raise TranslationError("Put header directives at the start of a line.", line=line, column=col)
            tokens.append(Token(raw, match.lastgroup, line, col))
        if "\n" in raw:
            line += raw.count("\n")
            col = len(raw.rsplit("\n", 1)[1]) + 1
        else:
            col += len(raw)
        pos = match.end()
    return tokens + [Token("<end of file>", "end", line, col)]


def convert(value, kind, at):
    if value.kind == kind:
        return value
    if value.kind is Kind.BOOL and kind is Kind.I32:
        return ir.Operation(Op.BOOL_TO_I32, (value,), kind)
    if value.kind is Kind.I32 and kind is Kind.BOOL:
        return ir.Operation(Op.NE, (value, ir.Literal(0, Kind.I32)), kind)
    raise error(at, "Expected an integer or boolean value.")


def decoded(t):
    out = []
    for m in re.finditer(r"\\(.)|([^\\])", t.text[1:-1]):
        if m[1] is None:
            if m[2] == "\x00":
                raise error(t, "Embedded NUL is not supported.")
            out.append(m[2])
        elif m[1] in ESCAPES:
            out.append(ESCAPES[m[1]])
        else:
            raise error(t, f"Unsupported escape \\{m[1]}.")
    return "".join(out)


def guarantees_return(body):
    return any(isinstance(s, ir.Return)
               or (isinstance(s, ir.Scope) and guarantees_return(s.body))
               or (isinstance(s, ir.If) and guarantees_return(s.then_body) and guarantees_return(s.else_body))
               for s in body)


class Parser:
    def __init__(self, tokens, *, cpp):
        self.tokens, self.cpp = tokens, cpp
        self.index = 0
        self.headers = set()
        self.using_std = False
        self.functions = {}
        self.main = False

    @property
    def current(self):
        return self.tokens[self.index]

    def take(self):
        t = self.current
        if t.category == "end":
            raise error(t, "Unexpected end of the source file.")
        self.index += 1
        return t

    def accept(self, text):
        return self.take() if self.current.text == text else None

    def expect(self, text):
        if self.current.text != text:
            raise error(self.current, f"Expected '{text}', found {self.current.text!r}.")
        return self.take()

    def name(self):
        t = self.take()
        if t.category != "word" or t.text in RESERVED:
            raise error(t, "Expected a supported identifier.")
        return t

    def kinds(self):
        return {"int", "bool"} if self.cpp or "stdbool.h" in self.headers else {"int"}

    def kind(self):
        t = self.take()
        if t.text not in self.kinds():
            raise error(t, "This subset supports int and bool (include <stdbool.h> for C bool).")
        return Kind.I32 if t.text == "int" else Kind.BOOL

    def setup(self):
        while self.current.category == "directive":
            t = self.take()
            inc = re.fullmatch(r"#[ \t]*include[ \t]*<([a-z.]+)>[ \t]*(?://.*)?", t.text)
            allowed = CPP_HEADERS if self.cpp else C_HEADERS
            if not inc or inc[1] not in allowed:
                raise error(t, "Only these standard header directives are allowed: " + ", ".join(sorted(allowed)) + ".")
            self.headers.add(inc[1])
        if self.cpp and self.accept("using"):
            self.expect("namespace")
            self.expect("std")
            self.expect(";")
            self.using_std = True

    def logical_result(self, expression, at):
        return expression if self.cpp else convert(expression, Kind.I32, at)

    def binary(self, token, left, right):
        _, op = OPS[token.text]
        if op in (Op.OR, Op.AND):
            args = tuple(convert(arg, Kind.BOOL, token) for arg in (left, right))
            return self.logical_result(ir.Operation(op, args, Kind.BOOL), token)
        args = tuple(convert(arg, Kind.I32, token) for arg in (left, right))
        if op in COMPARE:
            return self.logical_result(ir.Operation(op, args, Kind.BOOL), token)
        return ir.Operation(op, args, Kind.I32)

    def atom(self, env):
        t = self.take()
        if t.text == "(":
            value = self.expression(env)
            self.expect(")")
            return value
        if t.text in ("!", "-", "+"):
            value = self.atom(env)
            if t.text == "!":
                operation = ir.Operation(Op.NOT, (convert(value, Kind.BOOL, t),), Kind.BOOL)
                return self.logical_result(operation, t)
            return ir.Operation(Op.NEG if t.text == "-" else Op.POS,
                                (convert(value, Kind.I32, t),), Kind.I32)
        if t.category == "number":
            if len(t.text) > 1 and t.text.startswith("0"):
                raise error(t, "Use base-10 integer literals without leading zeros.")
            if len(t.text) > 10 or int(t.text) > 2**31 - 1:
                raise error(t, "Integer literal is outside the supported signed 32-bit range.")
            return ir.Literal(int(t.text), Kind.I32)
        if t.text in ("true", "false") and "bool" in self.kinds():
            # C11 <stdbool.h> true and false are integer macros.
            return ir.Literal(t.text == "true", Kind.BOOL) if self.cpp else ir.Literal(int(t.text == "true"), Kind.I32)
        if t.category == "string":
            parts = [decoded(t)]
            while self.current.category == "string":
                parts.append(decoded(self.take()))
            return ir.Literal("".join(parts), Kind.STR)
        if t.category == "word" and t.text not in RESERVED:
            if self.accept("("):
                if t.text not in self.functions or t.text == "main" or t.text in env:
                    raise error(t, "Only previously defined local helper functions can be called.")
                params, result = self.functions[t.text]
                args = []
                if self.current.text != ")":
                    while True:
                        args.append(self.argument(env))
                        if not self.accept(","):
                            break
                self.expect(")")
                if len(params) != len(args):
                    raise error(t, "Argument count does not match the function.")
                return ir.Call(t.text, tuple(convert(a, p.kind, t) for a, p in zip(args, params)), result)
            if t.text not in env:
                raise error(t, f"Unknown or uninitialized local variable '{t.text}'.")
            var = ir.Variable(t.text, env[t.text][0])
            if ir.is_array(var.kind):
                if self.accept("["):
                    index = convert(self.expression(env), Kind.I32, t)
                    self.expect("]")
                    return ir.Index(var, index, ir.IndexMode.ZERO_BASED)
                raise error(t, "Read a fixed-size array through arr[index]; pointer decay and aliases are unsupported.")
            return var
        raise error(t, f"Unsupported expression starting with {t.text!r}.")

    def argument(self, env):
        t = self.current
        if (t.category == "word" and t.text in env and ir.is_array(env[t.text][0])
                and self.tokens[self.index + 1].text in (",", ")")):
            self.take()
            return ir.ArrayRef(ir.Variable(t.text, env[t.text][0]))
        return self.expression(env)

    def expression(self, env, minimum=1):
        left = self.atom(env)
        while (spec := OPS.get(self.current.text)) and spec[0] >= minimum:
            operator = self.take()
            left = self.binary(operator, left, self.expression(env, spec[0] + 1))
        return left

    def update(self, env):
        prefix = self.take() if self.current.text in ("++", "--") else None
        name = self.name()
        if name.text not in env or not env[name.text][1]:
            raise error(name, "Update an initialized, mutable local variable.")
        var = ir.Variable(name.text, env[name.text][0])
        if isinstance(var.kind, ir.ArrayKind):
            if prefix or not self.accept("["):
                raise error(name, "Write an existing array element by index; do not replace the array.")
            index = convert(self.expression(env), Kind.I32, name)
            self.expect("]")
            self.expect("=")
            target = ir.Index(var, index, ir.IndexMode.ZERO_BASED)
            return ir.SetIndex(target, convert(self.expression(env), target.kind, name), rhs_first=True)
        op = prefix or self.take()
        if op.text in ("++", "--"):
            if var.kind is not Kind.I32:
                raise error(op, "Increment and decrement are supported only for int.")
            value = ir.Operation(Op.ADD if op.text == "++" else Op.SUB, (var, ir.Literal(1, Kind.I32)), Kind.I32)
        elif op.text == "=":
            value = self.expression(env)
        elif op.text in ("+=", "-=", "*=", "/=", "%="):
            value = self.binary(Token(op.text[0], op.category, op.line, op.column), var, self.expression(env))
        else:
            raise error(op, "Expected a local assignment or increment/decrement.")
        return ir.Assign(var, convert(value, var.kind, op), False)

    def declaration(self, env):
        is_const = self.accept("const") is not None
        kind, name = self.kind(), self.name()
        if name.text in env or name.text in self.functions:
            raise error(name, "Shadowing or redeclaring a name is not supported.")
        array = self.accept("[")
        count = None
        if array:
            if self.current.text != "]":
                size = self.take()
                if size.category != "number" or not re.fullmatch(r"[1-9][0-9]{0,3}", size.text) or int(size.text) > 1024:
                    raise error(size, "Use a decimal fixed-size array length of 1 to 1024.")
                count = int(size.text)
            self.expect("]")
        self.expect("=")
        if array:
            self.expect("{")
            values = []
            if self.current.text != "}":
                while True:
                    values.append(convert(self.expression(env), kind, name))
                    if not self.accept(",") or self.current.text == "}":
                        break
            self.expect("}")
            if not values or len(values) > 1024 or (count is not None and len(values) > count):
                raise error(name, "Use a nonempty fixed-size initializer no longer than its array.")
            size = count if count is not None else len(values)
            zero = ir.Literal(False if kind is Kind.BOOL else 0, kind)
            values += [zero] * (size - len(values))
            kind = ir.ArrayKind(kind, size)
            value = ir.ArrayLiteral(tuple(values), kind)
        else:
            value = convert(self.expression(env), kind, name)
        env[name.text] = (kind, not is_const)
        return ir.Assign(ir.Variable(name.text, kind), value, True)

    def output(self, env):
        token = self.current
        if not self.main:
            raise error(token, "Output is supported only in main; helpers must be pure calculations.")
        qualified = self.cpp and self.accept("std")
        if qualified:
            self.expect("::")
        op = self.take()
        if op.text == "cout":
            if not self.cpp or "iostream" not in self.headers or not (qualified or self.using_std):
                raise error(op, "Use std::cout with <iostream>.")
            parts, flush = [], False
            self.expect("<<")
            while True:
                if self.current.text == "std" or (self.using_std and self.current.text == "endl"):
                    if self.accept("std"):
                        self.expect("::")
                    self.expect("endl")
                    parts.append("\n")
                    flush = True
                    break
                if self.current.category == "char":
                    char = self.take()
                    val = decoded(char)
                    if len(val) != 1 or ord(val) > 127:
                        raise error(char, "Only single ASCII output characters are supported.")
                    parts.append(val)
                else:
                    value = self.expression(env, minimum=5)
                    if isinstance(value, ir.Literal) and value.kind is Kind.STR:
                        parts.append(value.value)
                    else:
                        parts.append(convert(value, Kind.I32, op) if value.kind is Kind.BOOL else value)
                if not self.accept("<<"):
                    break
            self.expect(";")
            writes = tuple(ir.Write((part,)) for part in parts)
            return writes + ((ir.Flush(),) if flush else ())
        if op.text not in ("printf", "puts"):
            raise error(op, "Only printf, puts, and std::cout output are supported.")
        if qualified and "cstdio" not in self.headers:
            raise error(op, "Use <cstdio> for std::printf or std::puts.")
        if not qualified and not ("stdio.h" in self.headers or (self.using_std and "cstdio" in self.headers)):
            raise error(op, "Include <stdio.h> for unqualified printf or puts.")
        self.expect("(")
        static = self.atom(env)
        if not isinstance(static, ir.Literal) or static.kind is not Kind.STR:
            raise error(op, "Use a literal format string or puts message.")
        args = []
        while self.accept(","):
            args.append(self.expression(env))
        self.expect(")")
        self.expect(";")
        if op.text == "puts":
            if args:
                raise error(op, "Use exactly one argument with puts.")
            return (ir.Write((static.value, "\n")),)
        parts = []
        i, cursor = 0, 0
        fmt = static.value
        for m in re.finditer(r"%(.|$)", fmt, re.DOTALL):
            parts.append(fmt[cursor:m.start()])
            cursor = m.end()
            spec = m[1]
            if spec == "%":
                parts.append("%")
            elif spec in ("d", "i", "s"):
                if i >= len(args):
                    raise error(op, "printf format and argument count do not match.")
                arg = args[i]
                if spec == "s":
                    if arg.kind is not Kind.STR:
                        raise error(op, "Use a string literal for %s.")
                else:
                    arg = convert(arg, Kind.I32, op)
                parts.append(arg)
                i += 1
            else:
                raise error(op, "printf supports %d, %i, %s, and %% only.")
        if i != len(args):
            raise error(op, "printf format and argument count do not match.")
        parts.append(fmt[cursor:])
        return (ir.Write(tuple(parts)),)

    def block(self, env, result, loop):
        self.expect("{")
        items = []
        while not self.accept("}"):
            items.extend(self.statement(env, result, loop))
        return tuple(items)

    def nested(self, env, result, loop):
        if self.current.text == "{":
            return self.block(env.copy(), result, loop)
        if not self.cpp and self.current.text in self.kinds() | {"const"}:
            raise error(self.current, "Put local declarations inside braces.")
        return self.statement(env.copy(), result, loop)

    def statement(self, env, result, loop):
        t = self.current
        if t.text == "{":
            return (ir.Scope(self.block(env.copy(), result, loop)),)
        if self.accept(";"):
            return ()
        if t.text in ("if", "while"):
            self.take()
            self.expect("(")
            cond = convert(self.expression(env), Kind.BOOL, t)
            self.expect(")")
            body = self.nested(env, result, loop or t.text == "while")
            if t.text == "while":
                return (ir.While(cond, body),)
            other = self.nested(env, result, loop) if self.accept("else") else ()
            return (ir.If(cond, body, other),)
        if self.accept("for"):
            self.expect("(")
            scope = env.copy()
            init = self.declaration(scope) if self.current.text in self.kinds() | {"const"} else self.update(scope)
            self.expect(";")
            cond = convert(self.expression(scope), Kind.BOOL, t)
            self.expect(";")
            step = self.update(scope)
            self.expect(")")
            body = self.nested(scope, result, True)
            return (ir.Scope((init, ir.While(cond, ir.insert_loop_update(body, step) + (step,)))),)
        if t.text in ("std", "printf", "puts", "cout"):
            return self.output(env)
        if self.accept("return"):
            value = self.expression(env)
            if self.main:
                if value != ir.Literal(0, Kind.I32):
                    raise error(t, "Use 'return 0;' in main. Other exit codes are unsupported.")
                stmt = ir.Return(None)
            else:
                stmt = ir.Return(convert(value, result, t))
        elif t.text in ("break", "continue"):
            self.take()
            if not loop:
                raise error(t, f"'{t.text}' must be inside a loop.")
            stmt = ir.Break() if t.text == "break" else ir.Continue()
        elif t.text in self.kinds() | {"const"}:
            stmt = self.declaration(env)
        elif t.text in ("++", "--"):
            stmt = self.update(env)
        elif t.category == "word" and t.text not in RESERVED:
            if self.tokens[self.index + 1].text == "(":
                stmt = ir.Evaluate(self.atom(env))
            else:
                stmt = self.update(env)
        else:
            raise error(t, f"Unsupported statement starting with {t.text!r}.")
        self.expect(";")
        return (stmt,)

    def program(self):
        self.setup()
        main, functions = None, []
        while self.current.category != "end":
            internal = self.accept("static")
            result, name = self.kind(), self.name()
            if name.text in self.functions:
                raise error(name, "Duplicate or overloaded function name.")
            self.expect("(")
            env, params = {}, []
            self.main = name.text == "main"
            if self.main:
                if result is not Kind.I32 or internal:
                    raise error(name, "Use int main() or int main(void).")
                self.accept("void")
            elif not self.accept("void") and self.current.text != ")":
                while True:
                    const = self.accept("const")
                    kind, p = self.kind(), self.name()
                    if self.accept("["):
                        if not const:
                            raise error(p, "Use const on a read-only array parameter.")
                        self.expect("]")
                        kind = ir.ArrayParam(kind)
                    if p.text in env or p.text in self.functions or p.text == name.text:
                        raise error(p, "Parameter names must be distinct and must not shadow functions.")
                    params.append(ir.Variable(p.text, kind))
                    env[p.text] = (kind, not const)
                    if not self.accept(","):
                        break
            self.expect(")")
            self.functions[name.text] = (tuple(params), result)
            body = self.block(env, result, False)
            if self.main:
                main = body
            else:
                if not guarantees_return(body):
                    raise error(name, "A helper must return a value on every branch.")
                functions.append(ir.Function(name.text, tuple(params), result, body))
        if main is None:
            raise error(self.current, "Supply a standalone program with int main().")
        return ir.Program(tuple(functions), main)


def lower_c(source: str) -> ir.Program:
    return Parser(tokenize(source), cpp=False).program()


def lower_cpp(source: str) -> ir.Program:
    return Parser(tokenize(source), cpp=True).program()
