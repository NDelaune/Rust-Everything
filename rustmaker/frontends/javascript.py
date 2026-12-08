"""Static lowering for a small, standalone Node-style JavaScript subset."""
from dataclasses import dataclass
import re

from .. import ir
from ..diagnostics import TranslationError
from ..ir import Kind, Op

RESERVED = set("""
    await break case catch class const continue debugger default delete do else enum export
    extends false finally for function if implements import in instanceof interface let new null
    package private protected public return static super switch this throw true try typeof var void
    while with yield console arguments eval
""".split())
LEX = re.compile(
    r"(?P<space>[ \t\v\f\n\r\u2028\u2029\uFEFF]+)|"
    r"(?P<comment>//[^\r\n\u2028\u2029]*|/\*[\s\S]*?\*/)|"
    r"""(?P<string>"(?:[^"\\\r\n\u2028\u2029]|\\[^\r\n\u2028\u2029])*"|'(?:[^'\\\r\n\u2028\u2029]|\\[^\r\n\u2028\u2029])*')|"""
    r"(?P<number>(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)|"
    r"(?P<word>[a-zA-Z_$][a-zA-Z0-9_$]*)|"
    r"(?P<symbol>===|!==|==|!=|\+\+|--|[+*/%-]=|<=|>=|&&|\|\||[{}()\[\]:;,.+*/%=!<>-])"
)
LINES = re.compile(r"\r\n|[\r\n\u2028\u2029]")
ESCAPES = {"b": "\b", "t": "\t", "n": "\n", "f": "\f", "r": "\r", "v": "\v",
           '"': '"', "'": "'", "\\": "\\"}
OPS = {
    "||": (1, Op.OR), "&&": (2, Op.AND),
    "===": (3, Op.EQ), "!==": (3, Op.NE),
    "<": (4, Op.LT), "<=": (4, Op.LE), ">": (4, Op.GT), ">=": (4, Op.GE),
    "+": (5, Op.FLOAT_ADD), "-": (5, Op.FLOAT_SUB),
    "*": (6, Op.FLOAT_MUL), "/": (6, Op.FLOAT_DIV), "%": (6, Op.FLOAT_REM),
}


@dataclass(frozen=True)
class Token:
    text: str
    category: str
    line: int
    column: int


@dataclass(frozen=True)
class FunctionSource:
    token: Token
    params: tuple[Token, ...]
    start: int
    param_types: tuple[Kind | ir.ArrayParam | None, ...] = ()
    result: Kind | None = None


def error(token, message):
    return TranslationError(message, line=token.line, column=token.column)


def tokenize(source):
    tokens, pos, line, col = [], 0, 1, 1
    while pos < len(source):
        match = LEX.match(source, pos)
        if not match:
            raise error(Token(source[pos], "", line, col), f"Unsupported JavaScript token {source[pos]!r}.")
        raw = match.group()
        if match.lastgroup not in ("space", "comment"):
            tokens.append(Token(raw, match.lastgroup, line, col))
        lines = LINES.split(raw)
        if len(lines) > 1:
            line += len(lines) - 1
            col = len(lines[-1]) + 1
        else:
            col += len(raw)
        pos = match.end()
    return tokens + [Token("<end of file>", "end", line, col)]


def require(expr, kind, token):
    if expr.kind != kind:
        raise error(token, f"Expected {kind}, found {expr.kind}. JavaScript coercion is not supported.")
    return expr


def lower_binary(token, left, right):
    _, op = OPS[token.text]
    if op in (Op.AND, Op.OR):
        require(left, Kind.BOOL, token)
        require(right, Kind.BOOL, token)
        result = Kind.BOOL
    elif op in (Op.EQ, Op.NE):
        require(right, left.kind, token)
        result = Kind.BOOL
    else:
        require(left, Kind.NUMBER, token)
        require(right, Kind.NUMBER, token)
        result = Kind.BOOL if op in (Op.LT, Op.LE, Op.GT, Op.GE) else Kind.NUMBER
    return ir.Operation(op, (left, right), result)


def guarantees_return(body):
    return any(isinstance(s, ir.Return)
               or (isinstance(s, ir.Scope) and guarantees_return(s.body))
               or (isinstance(s, ir.If) and guarantees_return(s.then_body) and guarantees_return(s.else_body))
               for s in body)


class Parser:
    def __init__(self, tokens, *, typescript=False):
        self.typescript = typescript
        self.tokens = tokens
        self.index = 0
        self.sources = {}
        self.active = set()
        self.lowered = {}
        self.calls = set()

    @property
    def current(self):
        return self.tokens[self.index]

    def take(self):
        t = self.current
        if t.category == "end":
            raise error(t, "Unexpected end of JavaScript source.")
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
            raise error(t, "Expected a supported JavaScript identifier.")
        return t

    def annotation(self, *, array=False):
        if not self.typescript or not self.accept(":"):
            return None
        t = self.take()
        types = {"number": Kind.NUMBER, "boolean": Kind.BOOL, "string": Kind.STR}
        if t.text not in types:
            raise error(t, "Supported TypeScript annotations are number, boolean, and string.")
        kind = types[t.text]
        if array and self.accept("["):
            self.expect("]")
            return ir.ArrayParam(kind)
        return kind

    def headers(self):
        if self.current.text in ("'use strict'", '"use strict"'):
            self.take()
            self.expect(";")
        while self.accept("function"):
            name = self.name()
            if name.text in self.sources:
                raise error(name, "Duplicate function name.")
            self.expect("(")
            params, types = [], []
            if self.current.text != ")":
                while True:
                    param = self.name()
                    if any(p.text == param.text for p in params):
                        raise error(param, "Duplicate function parameter.")
                    params.append(param)
                    types.append(self.annotation(array=True))
                    if not self.accept(","):
                        break
            self.expect(")")
            result = self.annotation()
            self.sources[name.text] = FunctionSource(name, tuple(params), self.index, tuple(types), result)
            self.expect("{")
            depth = 1
            while depth:
                t = self.take()
                depth += (t.text == "{") - (t.text == "}")

    def call(self, name, args):
        name_text = name.text
        source = self.sources.get(name_text)
        if source is None:
            raise error(name, "Only named functions defined at the top of this file can be called.")
        if len(args) != len(source.params):
            raise error(name, "Supply exactly one argument per parameter.")
        for value, declared in zip(args, source.param_types):
            if declared is not None:
                require(value, declared, name)
        if name_text in self.active:
            raise error(name, "Recursive functions are not supported.")
        signature = (name_text, tuple(a.kind for a in args))
        if signature not in self.lowered:
            if len(self.lowered) + len(self.active) >= 128:
                raise error(name, "Too many distinct function signatures for this prototype.")
            env = {}
            for p, a in zip(source.params, args):
                if p.text in self.sources:
                    raise error(p, "A parameter may not shadow a function name in this subset.")
                env[p.text] = (a.kind, True)
            returns = []
            saved = self.index
            self.index = source.start
            self.active.add(name_text)
            try:
                body = self.block(env, returns, False)
            finally:
                self.active.remove(name_text)
                self.index = saved
            if not guarantees_return(body):
                raise error(source.token, "Return a value on every branch of this function.")
            result, _ = returns[0]
            if source.result is not None and result is not source.result:
                raise error(returns[0][1], f"Expected return type {source.result}, found {result}.")
            for kind, token in returns[1:]:
                if kind is not result:
                    raise error(token, "All returns in a function call must have the same type.")
            params = tuple(ir.Variable(p.text, a.kind) for p, a in zip(source.params, args))
            fn = ir.Function(f"js_{len(self.lowered)}_{name_text}", params, result, body)
            self.lowered[signature] = fn
            self.calls.add(name_text)
        fn = self.lowered[signature]
        return ir.Call(fn.name, tuple(args), fn.result)

    def atom(self, env):
        t = self.take()
        if t.text == "(":
            expr = self.expression(env)
            self.expect(")")
            return expr
        if t.text in ("!", "-", "+"):
            expr = self.atom(env)
            kind = Kind.BOOL if t.text == "!" else Kind.NUMBER
            require(expr, kind, t)
            op = {"!": Op.NOT, "-": Op.FLOAT_NEG, "+": Op.POS}[t.text]
            return ir.Operation(op, (expr,), kind)
        if t.category == "number":
            if re.match(r"0[0-9]", t.text):
                raise error(t, "Only decimal JavaScript Number literals without leading zeros are supported.")
            return ir.Literal(float(t.text), Kind.NUMBER)
        if t.text in ("true", "false"):
            return ir.Literal(t.text == "true", Kind.BOOL)
        if t.category == "string":
            result = []
            for match in re.finditer(r"\\(.)|([^\\])", t.text[1:-1]):
                if match[1] is not None:
                    if match[1] not in ESCAPES:
                        raise error(t, f"Unsupported JavaScript string escape: \\{match[1]}.")
                    result.append(ESCAPES[match[1]])
                else:
                    result.append(match[2])
            return ir.Literal("".join(result), Kind.STR)
        if t.category == "word" and t.text not in RESERVED:
            if self.accept("("):
                args = []
                if self.current.text != ")":
                    while True:
                        args.append(self.argument(env))
                        if not self.accept(","):
                            break
                self.expect(")")
                return self.call(t, args)
            if t.text not in env:
                raise error(t, f"Unknown or uninitialized local variable '{t.text}'.")
            var = ir.Variable(t.text, env[t.text][0])
            if ir.is_array(var.kind):
                if self.accept("["):
                    index = require(self.expression(env), Kind.NUMBER, t)
                    self.expect("]")
                    return ir.Index(var, index, ir.IndexMode.NUMBER)
                if self.accept("."):
                    self.expect("length")
                    return ir.Length(var, Kind.NUMBER)
                raise error(t, "Read an array through arr[index] or arr.length; aliases are unsupported.")
            return var
        raise error(t, f"Unsupported JavaScript expression starting with {t.text!r}.")

    def argument(self, env):
        t = self.current
        if (t.category == "word" and t.text in env and ir.is_array(env[t.text][0])
                and self.tokens[self.index + 1].text in (",", ")")):
            self.take()
            return ir.ArrayRef(ir.Variable(t.text, env[t.text][0]))
        return self.expression(env)

    def expression(self, env, minimum=1):
        left = self.atom(env)
        while (op := OPS.get(self.current.text)) and op[0] >= minimum:
            token = self.take()
            left = lower_binary(token, left, self.expression(env, op[0] + 1))
        if self.current.text in ("==", "!="):
            raise error(self.current, "Use strict equality (=== or !==), not coercing equality.")
        return left

    def declaration(self, env):
        binding = self.take()
        name = self.name()
        if name.text in self.sources or name.text in env:
            raise error(name, "Shadowing or redeclaring a name is not supported.")
        annotation = self.annotation(array=True)
        self.expect("=")
        if self.accept("["):
            values = []
            if self.current.text != "]":
                while True:
                    values.append(self.expression(env))
                    if not self.accept(",") or self.current.text == "]":
                        break
            self.expect("]")
            if not values:
                raise error(name, "Use a nonempty, fixed-size array literal.")
            element = values[0].kind
            for value in values:
                require(value, element, name)
            value = ir.ArrayLiteral(tuple(values), ir.ArrayKind(element, len(values)))
        else:
            value = self.expression(env)
        if isinstance(annotation, ir.ArrayParam):
            if not isinstance(value.kind, ir.ArrayKind) or value.kind.element is not annotation.element:
                raise error(name, f"Expected a {annotation.element}[] array.")
        elif annotation is not None:
            require(value, annotation, name)
        env[name.text] = (value.kind, binding.text == "let")
        return ir.Assign(ir.Variable(name.text, value.kind), value, True)

    def update(self, env):
        prefix = self.take() if self.current.text in ("++", "--") else None
        name = self.name()
        if name.text not in env:
            raise error(name, "Assign or update an initialized local variable.")
        kind, mutable = env[name.text]
        if isinstance(kind, ir.ArrayParam):
            raise error(name, "Array parameters are read-only in this subset.")
        if isinstance(kind, ir.ArrayKind):
            if prefix or not self.accept("["):
                raise error(name, "Write an existing array element by index; do not replace the array.")
            index = require(self.expression(env), Kind.NUMBER, name)
            self.expect("]")
            self.expect("=")
            value = require(self.expression(env), kind.element, name)
            target = ir.Index(ir.Variable(name.text, kind), index, ir.IndexMode.NUMBER)
            return ir.SetIndex(target, value)
        if not mutable:
            raise error(name, "Cannot assign to a const binding.")
        var = ir.Variable(name.text, kind)
        op = prefix or self.take()
        if op.text in ("++", "--"):
            if not prefix and op.line != name.line:
                raise error(op, "Postfix update must be on the same line as its variable.")
            require(var, Kind.NUMBER, op)
            value = ir.Operation(Op.FLOAT_ADD if op.text == "++" else Op.FLOAT_SUB,
                                 (var, ir.Literal(1.0, Kind.NUMBER)), Kind.NUMBER)
        elif op.text == "=":
            value = self.expression(env)
        elif op.text in ("+=", "-=", "*=", "/=", "%="):
            value = lower_binary(Token(op.text[0], op.category, op.line, op.column), var, self.expression(env))
        else:
            raise error(op, "Expected a local assignment or increment/decrement.")
        return ir.Assign(var, require(value, kind, op), False)

    def block(self, env, returns, loop):
        self.expect("{")
        body = []
        while not self.accept("}"):
            body.extend(self.statement(env, returns, loop))
        return tuple(body)

    def nested(self, env, returns, loop):
        if self.current.text == "{":
            return self.block(env.copy(), returns, loop)
        if self.current.text in ("let", "const"):
            raise error(self.current, "Put a block declaration inside braces.")
        return self.statement(env.copy(), returns, loop)

    def statement(self, env, returns, loop):
        t = self.current
        if t.text == "{":
            return (ir.Scope(self.block(env.copy(), returns, loop)),)
        if self.accept(";"):
            return ()
        if t.text in ("if", "while"):
            self.take()
            self.expect("(")
            condition = require(self.expression(env), Kind.BOOL, t)
            self.expect(")")
            body = self.nested(env, returns, loop or t.text == "while")
            if t.text == "while":
                return (ir.While(condition, body),)
            otherwise = self.nested(env, returns, loop) if self.accept("else") else ()
            return (ir.If(condition, body, otherwise),)
        if self.accept("for"):
            self.expect("(")
            nested_env = env.copy()
            init = self.declaration(nested_env) if self.current.text in ("let", "const") else self.update(nested_env)
            self.expect(";")
            cond = require(self.expression(nested_env), Kind.BOOL, t)
            self.expect(";")
            step = self.update(nested_env)
            self.expect(")")
            body = self.nested(nested_env, returns, True)
            return (ir.Scope((init, ir.While(cond, ir.insert_loop_update(body, step) + (step,)))),)
        if self.accept("console"):
            for part in (".", "log", "("):
                self.expect(part)
            args = () if self.current.text == ")" else (self.expression(env),)
            if self.current.text == ",":
                raise error(self.current, "Use one console.log argument per call in this subset.")
            self.expect(")")
            stmt = ir.PrintLine(args, number_text=ir.NumberText.JS_CONSOLE)
        elif self.accept("return"):
            if returns is None:
                raise error(t, "Return is only supported inside a function.")
            if self.current.line != t.line or self.current.text == ";":
                raise error(t, "Return a value on the same line as 'return'.")
            value = self.expression(env)
            returns.append((value.kind, t))
            stmt = ir.Return(value)
        elif t.text in ("break", "continue"):
            self.take()
            if not loop:
                raise error(t, f"'{t.text}' must be inside a loop.")
            stmt = ir.Break() if t.text == "break" else ir.Continue()
        elif t.text in ("let", "const"):
            stmt = self.declaration(env)
        elif t.text in ("++", "--"):
            stmt = self.update(env)
        elif t.category == "word" and t.text not in RESERVED:
            if self.tokens[self.index + 1].text == "(":
                stmt = ir.Evaluate(self.atom(env))
            else:
                stmt = self.update(env)
        else:
            raise error(t, f"Unsupported JavaScript statement starting with {t.text!r}.")
        self.expect(";")
        return (stmt,)

    def parse(self):
        self.headers()
        env, body = {}, []
        while self.current.category != "end":
            body.extend(self.statement(env, None, False))
        for name, source in self.sources.items():
            if name not in self.calls:
                raise error(source.token, "Call this function so Rust Everything can infer its parameter types.")
        return ir.Program(tuple(self.lowered.values()), tuple(body))


def lower(source: str) -> ir.Program:
    return Parser(tokenize(source)).parse()


def lower_ts(source: str) -> ir.Program:
    return Parser(tokenize(source), typescript=True).parse()
