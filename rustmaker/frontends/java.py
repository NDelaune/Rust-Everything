"""Read a deliberately small standalone Java subset without running the source."""
from dataclasses import dataclass
import re

from .. import ir
from ..diagnostics import TranslationError
from ..ir import Kind, Op

TYPES = {"int": Kind.I32, "long": Kind.INT, "boolean": Kind.BOOL, "String": Kind.STR}
NUMERIC = (Kind.I32, Kind.INT)
RESERVED = set("""
    abstract assert boolean break byte case catch char class const continue default do double
    else enum extends final finally float for goto if implements import instanceof int interface
    long native new package private protected public return short static strictfp super switch
    synchronized this throw throws transient try void volatile while true false null _ String System
""".split())
LEX = re.compile(
    r'(?P<space>[ \t\f\n]+)|(?P<comment>//[^\n]*|/\*[\s\S]*?\*/)|'
    r'(?P<string>"(?:[^"\\\n]|\\[^\n])*")|(?P<number>[0-9]+[lL]?)|'
    r'(?P<word>[a-zA-Z_$][a-zA-Z0-9_$]*)|'
    r'(?P<symbol>\+\+|--|[+*/%=-]=|!=|<=|>=|&&|\|\||[{}()\[\];,.+*/%=!<>-])'
)
ESCAPES = {"b": "\b", "t": "\t", "n": "\n", "f": "\f", "r": "\r", "s": " ", '"': '"',
           "'": "'", "\\": "\\"}
BINARY = {
    "||": (1, Op.OR), "&&": (2, Op.AND),
    "==": (3, Op.EQ), "!=": (3, Op.NE),
    "<": (4, Op.LT), "<=": (4, Op.LE), ">": (4, Op.GT), ">=": (4, Op.GE),
    "+": (5, Op.WRAP_ADD), "-": (5, Op.WRAP_SUB),
    "*": (6, Op.WRAP_MUL), "/": (6, Op.TRUNC_DIV), "%": (6, Op.TRUNC_MOD),
}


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
    u = re.search(r"\\u", source)
    if u:
        raise TranslationError("Java Unicode escapes are outside this subset.",
                               line=source.count("\n", 0, u.start()) + 1,
                               column=u.start() - source.rfind("\n", 0, u.start()))
    tokens, pos, line, col = [], 0, 1, 1
    while pos < len(source):
        m = LEX.match(source, pos)
        if not m:
            raise TranslationError(f"Unsupported Java token starting with {source[pos]!r}.",
                                   line=line, column=col)
        raw = m.group()
        if m.lastgroup not in ("space", "comment"):
            tokens.append(Token(raw, m.lastgroup, line, col))
        line += raw.count("\n")
        col = len(raw.rsplit("\n", 1)[1]) + 1 if "\n" in raw else col + len(raw)
        pos = m.end()
    tokens.append(Token("<end of file>", "end", line, col))
    return tokens


@dataclass(frozen=True)
class Method:
    name: Token
    params: tuple[ir.Variable, ...]
    result: Kind | None
    body_start: int
    main_arg: str | None = None


def widen(value, expected, at):
    if value.kind == expected:
        return value
    if value.kind is Kind.I32 and expected is Kind.INT:
        return ir.Operation(Op.WIDEN, (value,), Kind.INT)
    raise error(at, f"Expected {expected}, found {value.kind}.")


def binary(at, left, right):
    _, op = BINARY[at.text]
    if op in (Op.AND, Op.OR):
        operands = (widen(left, Kind.BOOL, at), widen(right, Kind.BOOL, at))
        return ir.Operation(op, operands, Kind.BOOL)
    if op in (Op.EQ, Op.NE) and left.kind is right.kind is Kind.BOOL:
        return ir.Operation(op, (left, right), Kind.BOOL)
    if left.kind not in NUMERIC or right.kind not in NUMERIC:
        raise error(at, "This operator needs integers; String concatenation and reference equality are unsupported.")
    kind = Kind.INT if Kind.INT in (left.kind, right.kind) else Kind.I32
    operands = (widen(left, kind, at), widen(right, kind, at))
    result = Kind.BOOL if op in (Op.EQ, Op.NE, Op.LT, Op.LE, Op.GT, Op.GE) else kind
    return ir.Operation(op, operands, result)


def guaranteed_return(body):
    return any(isinstance(s, ir.Return)
               or (isinstance(s, ir.Scope) and guaranteed_return(s.body))
               or (isinstance(s, ir.If) and guaranteed_return(s.then_body) and guaranteed_return(s.else_body))
               for s in body)


class Parser:
    def __init__(self, tokens):
        self.tokens = tokens
        self.index = 0
        self.methods = {}
        self.java_main_arg = None

    @property
    def current(self):
        return self.tokens[self.index]

    def take(self):
        t = self.current
        if t.category == "end":
            raise error(t, "Unexpected end of Java source.")
        self.index += 1
        return t

    def accepts(self, text):
        if self.current.text == text:
            return self.take()
        return None

    def expect(self, text):
        if self.current.text != text:
            raise error(self.current, f"Expected '{text}', found {self.current.text!r}.")
        return self.take()

    def name(self):
        t = self.take()
        if t.category != "word" or t.text in RESERVED:
            raise error(t, "Expected a supported Java identifier.")
        return t

    def kind(self):
        t = self.take()
        if t.text not in TYPES:
            raise error(t, "Supported Java types are int, long, boolean, and String.")
        return TYPES[t.text]

    def signatures(self):
        self.accepts("public")
        self.expect("class")
        name = self.name()
        if name.text in {"var", "record", "yield", "sealed", "permits"}:
            raise error(name, "Unsupported Java class name.")
        self.expect("{")
        while not self.accepts("}"):
            access = self.take().text if self.current.text in {"public", "private", "protected"} else None
            self.expect("static")
            result = None if self.accepts("void") else self.kind()
            method = self.name()
            if method.text in self.methods:
                raise error(method, "Method overloading is not supported.")
            self.expect("(")
            args, main_arg = [], None
            if method.text == "main":
                if access != "public" or result is not None:
                    raise error(method, "Use public static void main(String[] args).")
                self.expect("String")
                self.expect("[")
                self.expect("]")
                main_arg = self.name().text
            else:
                if result is None:
                    raise error(method, "Only main may return void in this version.")
                if self.current.text != ")":
                    while True:
                        kind = self.kind()
                        if self.accepts("["):
                            self.expect("]")
                            kind = ir.ArrayParam(kind)
                        token = self.name()
                        if any(p.name == token.text for p in args):
                            raise error(token, "Duplicate method parameter.")
                        args.append(ir.Variable(token.text, kind))
                        if not self.accepts(","):
                            break
            self.expect(")")
            self.methods[method.text] = Method(method, tuple(args), result, self.index, main_arg)
            self.expect("{")
            depth = 1
            while depth:
                token = self.take()
                depth += (token.text == "{") - (token.text == "}")
        if self.current.category != "end":
            raise error(self.current, "Expected exactly one class in the file.")
        if "main" not in self.methods:
            raise error(name, "This version needs a public static void main(String[] args).")

    def parse_integer(self, t, *, negative=False):
        kind = Kind.INT if t.text[-1] in "lL" else Kind.I32
        digits = t.text[:-1] if kind is Kind.INT else t.text
        if len(digits) > 1 and digits.startswith("0"):
            raise error(t, "Only base-10 Java integer literals without leading zeros are supported.")
        bound = 2**(63 if kind is Kind.INT else 31)
        if len(digits) > 19 or int(digits) > bound - (not negative):
            raise error(t, f"Integer literal exceeds the range for {kind}.")
        return ir.Literal(int(digits) * (-1 if negative else 1), kind)

    def atom(self, env):
        t = self.take()
        if t.text == "(":
            value = self.expression(env)
            self.expect(")")
            return value
        if t.text in ("!", "-", "+"):
            if t.text == "-" and self.current.category == "number":
                return self.parse_integer(self.take(), negative=True)
            value = self.atom(env)
            if t.text == "!":
                return ir.Operation(Op.NOT, (widen(value, Kind.BOOL, t),), Kind.BOOL)
            if value.kind not in NUMERIC:
                raise error(t, "Unary +/- requires an integer.")
            return ir.Operation(Op.WRAP_NEG if t.text == "-" else Op.POS, (value,), value.kind)
        if t.category == "number":
            return self.parse_integer(t)
        if t.text in ("true", "false"):
            return ir.Literal(t.text == "true", Kind.BOOL)
        if t.category == "string":
            pieces = []
            for m in re.finditer(r"\\(.)|([^\\])", t.text[1:-1]):
                if m[1] is None:
                    if 0xD800 <= ord(m[2]) < 0xE000:
                        raise error(t, "String literals need Unicode scalar values.")
                    pieces.append(m[2])
                elif m[1] not in ESCAPES:
                    raise error(t, f"Unsupported Java string escape: \\{m[1]}.")
                else:
                    pieces.append(ESCAPES[m[1]])
            return ir.Literal("".join(pieces), Kind.STR)
        if t.category == "word" and t.text not in RESERVED:
            if self.accepts("("):
                method = self.methods.get(t.text)
                if method is None or method.result is None:
                    raise error(t, "Only supported static helpers in this class can be called.")
                params = []
                if self.current.text != ")":
                    while True:
                        params.append(self.argument(env))
                        if not self.accepts(","):
                            break
                self.expect(")")
                if len(params) != len(method.params):
                    raise error(t, "Argument count does not match the method.")
                return ir.Call(t.text, tuple(widen(v, p.kind, t) for v, p in zip(params, method.params)),
                               method.result)
            if t.text in env:
                var = ir.Variable(t.text, env[t.text])
                if ir.is_array(var.kind):
                    if self.accepts("["):
                        index = widen(self.expression(env), Kind.I32, t)
                        self.expect("]")
                        return ir.Index(var, index, ir.IndexMode.ZERO_BASED)
                    if self.accepts("."):
                        self.expect("length")
                        return ir.Length(var, Kind.I32)
                    raise error(t, "Read an array through arr[index] or arr.length; aliases are unsupported.")
                return var
            if t.text == self.java_main_arg:
                raise error(t, "Command-line arguments and arrays are not supported.")
            raise error(t, f"Unknown or uninitialized local variable '{t.text}'.")
        raise error(t, f"Unsupported Java expression starting with {t.text!r}.")

    def argument(self, env):
        t = self.current
        if (t.category == "word" and ir.is_array(env.get(t.text))
                and self.tokens[self.index + 1].text in (",", ")")):
            self.take()
            return ir.ArrayRef(ir.Variable(t.text, env[t.text]))
        return self.expression(env)

    def expression(self, env, minimum=1):
        left = self.atom(env)
        while (entry := BINARY.get(self.current.text)) and entry[0] >= minimum:
            op = self.take()
            right = self.expression(env, entry[0] + 1)
            left = binary(op, left, right)
        return left

    def update(self, env):
        prefix = self.take() if self.current.text in ("++", "--") else None
        name = self.name()
        if name.text not in env:
            raise error(name, "Assign or update an initialized local variable.")
        var = ir.Variable(name.text, env[name.text])
        if isinstance(var.kind, ir.ArrayParam):
            raise error(name, "Array parameters are read-only in this subset.")
        if isinstance(var.kind, ir.ArrayKind):
            if prefix or not self.accepts("["):
                raise error(name, "Write an existing array element by index; do not replace the array.")
            index = widen(self.expression(env), Kind.I32, name)
            self.expect("]")
            self.expect("=")
            target = ir.Index(var, index, ir.IndexMode.ZERO_BASED)
            return ir.SetIndex(target, widen(self.expression(env), target.kind, name))
        op = prefix or self.take()
        if op.text in ("++", "--"):
            if var.kind not in NUMERIC:
                raise error(op, "Increment and decrement require an integer.")
            value = ir.Operation(Op.WRAP_ADD if op.text == "++" else Op.WRAP_SUB,
                                 (var, ir.Literal(1, var.kind)), var.kind)
        elif op.text == "=":
            value = self.expression(env)
        elif op.text in ("+=", "-=", "*=", "/=", "%="):
            value = binary(Token(op.text[0], op.category, op.line, op.column), var, self.expression(env))
        else:
            raise error(op, "Expected assignment, compound assignment, or increment/decrement.")
        return ir.Assign(var, widen(value, var.kind, op), False)

    def declare(self, env):
        kind = self.kind()
        array = self.accepts("[")
        if array:
            self.expect("]")
        name = self.name()
        if name.text in env or name.text == self.java_main_arg:
            raise error(name, "A Java local variable cannot shadow another local or parameter.")
        self.expect("=")
        if array:
            if self.accepts("new"):
                new_kind = self.kind()
                if new_kind is not kind:
                    raise error(name, "Array initializer type must match its declaration.")
                self.expect("[")
                self.expect("]")
            self.expect("{")
            values = []
            if self.current.text != "}":
                while True:
                    values.append(widen(self.expression(env), kind, name))
                    if not self.accepts(",") or self.current.text == "}":
                        break
            self.expect("}")
            if not values:
                raise error(name, "Use a nonempty, fixed-size array initializer.")
            kind = ir.ArrayKind(kind, len(values))
            value = ir.ArrayLiteral(tuple(values), kind)
        else:
            value = widen(self.expression(env), kind, name)
        env[name.text] = kind
        return ir.Assign(ir.Variable(name.text, kind), value, True)

    def block(self, env, result, loop):
        self.expect("{")
        body = []
        while not self.accepts("}"):
            body.extend(self.statement(env, result, loop))
        return tuple(body)

    def nested(self, env, result, loop):
        if self.current.text == "{":
            return self.block(env.copy(), result, loop)
        if self.current.text in TYPES:
            raise error(self.current, "Put a local declaration inside braces.")
        return self.statement(env.copy(), result, loop)

    def statement(self, env, result, loop):
        t = self.current
        if t.text == "{":
            return (ir.Scope(self.block(env.copy(), result, loop)),)
        if self.accepts(";"):
            return ()
        if t.text in ("if", "while"):
            self.take()
            self.expect("(")
            condition = widen(self.expression(env), Kind.BOOL, t)
            self.expect(")")
            body = self.nested(env, result, loop or t.text == "while")
            if t.text == "while":
                return (ir.While(condition, body),)
            fallback = self.nested(env, result, loop) if self.accepts("else") else ()
            return (ir.If(condition, body, fallback),)
        if self.accepts("for"):
            self.expect("(")
            scope = env.copy()
            init = self.declare(scope) if self.current.text in TYPES else self.update(scope)
            self.expect(";")
            condition = widen(self.expression(scope), Kind.BOOL, t)
            self.expect(";")
            update = self.update(scope)
            self.expect(")")
            body = self.nested(scope, result, True)
            return (ir.Scope((init, ir.While(condition, ir.insert_loop_update(body, update) + (update,)))),)
        if self.accepts("System"):
            for part in (".", "out", ".", "println", "("):
                self.expect(part)
            stmt = ir.PrintLine(() if self.current.text == ")" else (self.expression(env),))
            self.expect(")")
        elif self.accepts("return"):
            stmt = ir.Return(widen(self.expression(env), result, t) if result is not None else None)
        elif t.text in ("break", "continue"):
            self.take()
            if not loop:
                raise error(t, f"'{t.text}' must be inside a loop.")
            stmt = ir.Break() if t.text == "break" else ir.Continue()
        elif t.text in TYPES:
            stmt = self.declare(env)
        elif t.category == "word" and t.text not in RESERVED and self.tokens[self.index + 1].text == "(":
            call = self.atom(env)
            stmt = ir.Evaluate(call)
        elif t.text in ("++", "--") or (t.category == "word" and t.text not in RESERVED):
            stmt = self.update(env)
        else:
            raise error(t, f"Unsupported Java statement starting with {t.text!r}.")
        self.expect(";")
        return (stmt,)

    def program(self):
        self.signatures()
        functions = []
        main = ()
        for method in self.methods.values():
            self.index = method.body_start
            self.java_main_arg = method.main_arg
            body = self.block({p.name: p.kind for p in method.params}, method.result, False)
            if method.result is None:
                main = body
            else:
                if not guaranteed_return(body):
                    raise error(method.name, "A typed method must explicitly return on every branch.")
                functions.append(ir.Function(method.name.text, method.params, method.result, body))
        return ir.Program(tuple(functions), main)


def lower(source: str) -> ir.Program:
    return Parser(tokenize(source)).program()
