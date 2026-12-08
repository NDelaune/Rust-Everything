"""Standalone Go console programs with 64-bit int and no external dependencies."""
from .. import ir
from ..ir import Kind, Op
from .c_family import Token, decoded, error, guarantees_return, tokenize

TYPES = {"int": Kind.INT, "bool": Kind.BOOL, "string": Kind.STR}
KEYWORDS = set("""
    break default func interface select case defer go map struct chan else goto package switch
    const fallthrough if range type continue for import return var
""".split())
NAMES_RESERVED = KEYWORDS | {"main", "fmt", "true", "false", "nil", "int", "bool", "string", "_"}
BOUNDS = range(-(2**63), 2**63)
OPS = {
    "||": (1, Op.OR), "&&": (2, Op.AND),
    "==": (3, Op.EQ), "!=": (3, Op.NE), "<": (3, Op.LT), "<=": (3, Op.LE),
    ">": (3, Op.GT), ">=": (3, Op.GE),
    "+": (4, Op.WRAP_ADD), "-": (4, Op.WRAP_SUB),
    "*": (5, Op.WRAP_MUL), "/": (5, Op.TRUNC_DIV), "%": (5, Op.TRUNC_MOD),
}
ARITH = {Op.WRAP_ADD, Op.WRAP_SUB, Op.WRAP_MUL, Op.TRUNC_DIV, Op.TRUNC_MOD}


def semicolons(tokens):
    old = None
    for t in tokens:
        if old and (t.line > old.line or t.category == "end") and (
            old.category in ("number", "string", "char")
            or (old.category == "word" and old.text not in KEYWORDS)
            or old.text in ("break", "continue", "fallthrough", "return", ")", "]", "}", "++", "--")
        ):
            yield Token(";", "symbol", old.line, old.column + len(old.text))
        yield t
        old = t


def require(value, kind, t):
    if value.kind is not kind:
        raise error(t, f"Expected {kind}, found {value.kind}.")
    return value


def literal_int(n, t):
    if n not in BOUNDS:
        raise error(t, "Constant outside this subset's signed 64-bit int range.")
    return ir.Literal(n, Kind.INT)


class Parser:
    def __init__(self, tokens):
        self.tokens = tuple(semicolons(tokens))
        self.i = 0
        self.functions = {}
        self.fmt = False

    @property
    def current(self):
        return self.tokens[self.i]

    def take(self):
        token = self.current
        if token.category == "end":
            raise error(token, "Unexpected end of Go source.")
        self.i += 1
        return token

    def accept(self, text):
        return self.take() if self.current.text == text else None

    def expect(self, text):
        if self.current.text != text:
            raise error(self.current, f"Expected '{text}', found {self.current.text!r}.")
        return self.take()

    def separator(self):
        if self.current.text != "}":
            self.expect(";")

    def name(self):
        token = self.take()
        if token.category != "word" or token.text in NAMES_RESERVED:
            raise error(token, "Expected a supported Go identifier.")
        return token

    def kind(self):
        token = self.take()
        if token.text not in TYPES:
            raise error(token, "Supported Go types are int (64-bit), bool, and string.")
        return TYPES[token.text]

    def arithmetic(self, op, a, b, t):
        if not all(isinstance(v, ir.Literal) for v in (a, b)):
            return ir.Operation(op, (a, b), Kind.INT)
        x, y = a.value, b.value
        if op is Op.WRAP_ADD:
            n = x + y
        elif op is Op.WRAP_SUB:
            n = x - y
        elif op is Op.WRAP_MUL:
            n = x * y
        else:
            if y == 0:
                raise error(t, "Constant divisor must not be zero.")
            q = (abs(x) // abs(y)) * (-1 if (x < 0) != (y < 0) else 1)
            n = q if op is Op.TRUNC_DIV else x - q * y
        return literal_int(n, t)

    def binary(self, t, a, b):
        _, op = OPS[t.text]
        if op in (Op.OR, Op.AND):
            return ir.Operation(op, (require(a, Kind.BOOL, t), require(b, Kind.BOOL, t)), Kind.BOOL)
        if op in (Op.EQ, Op.NE):
            return ir.Operation(op, (a, require(b, a.kind, t)), Kind.BOOL)
        require(a, Kind.INT, t)
        require(b, Kind.INT, t)
        if op in ARITH:
            return self.arithmetic(op, a, b, t)
        return ir.Operation(op, (a, b), Kind.BOOL)

    def atom(self, env):
        t = self.take()
        if t.text == "(":
            result = self.expression(env)
            self.expect(")")
            return result
        if t.text in ("+", "-", "!"):
            if t.text == "-" and self.current.text == str(2**63):
                self.take()
                return literal_int(-(2**63), t)
            expr = self.atom(env)
            if t.text == "!":
                return ir.Operation(Op.NOT, (require(expr, Kind.BOOL, t),), Kind.BOOL)
            require(expr, Kind.INT, t)
            if t.text == "+":
                return expr
            if isinstance(expr, ir.Literal):
                return literal_int(-expr.value, t)
            return ir.Operation(Op.WRAP_NEG, (expr,), Kind.INT)
        if t.category == "number":
            if len(t.text) > 1 and t.text.startswith("0"):
                raise error(t, "Use decimal Go integer literals without leading zeros.")
            if len(t.text) > 19:
                raise error(t, "Constant outside this subset's signed 64-bit int range.")
            return literal_int(int(t.text), t)
        if t.category == "string":
            return ir.Literal(decoded(t), Kind.STR)
        if t.text in ("true", "false"):
            return ir.Literal(t.text == "true", Kind.BOOL)
        if t.category == "word" and t.text not in NAMES_RESERVED:
            if self.accept("("):
                if t.text not in self.functions or t.text in env:
                    raise error(t, "Call a local helper defined above this function.")
                params, kind = self.functions[t.text]
                args = self.arguments(env)
                if len(args) != len(params):
                    raise error(t, "Argument count does not match the function.")
                return ir.Call(t.text, tuple(require(a, p.kind, t) for a, p in zip(args, params)), kind)
            if t.text in env:
                return ir.Variable(t.text, env[t.text])
            raise error(t, f"Unknown or uninitialized local '{t.text}'.")
        raise error(t, f"Unsupported Go expression starting with {t.text!r}.")

    def arguments(self, env):
        values = []
        if self.current.text != ")":
            while True:
                values.append(self.expression(env))
                if not self.accept(",") or self.current.text == ")":
                    break
        self.expect(")")
        return tuple(values)

    def expression(self, env, minimum=1):
        expr = self.atom(env)
        while (spec := OPS.get(self.current.text)) and spec[0] >= minimum:
            token = self.take()
            expr = self.binary(token, expr, self.expression(env, spec[0] + 1))
        return expr

    def declaration(self, env):
        var = self.accept("var")
        name = self.name()
        if name.text in env or name.text in self.functions:
            raise error(name, "Shadowing or redeclaring a name is unsupported.")
        kind = self.kind() if var and self.current.text in TYPES else None
        self.expect("=" if var else ":=")
        expr = self.expression(env)
        if kind is not None:
            require(expr, kind, name)
        env[name.text] = expr.kind
        return ir.Assign(ir.Variable(name.text, expr.kind), expr, True)

    def is_declaration(self):
        t = self.current
        return t.text == "var" or (t.category == "word" and self.tokens[self.i + 1].text == ":=")

    def update(self, env):
        name = self.name()
        if name.text not in env:
            raise error(name, "Assign or update an initialized Go local.")
        variable = ir.Variable(name.text, env[name.text])
        op = self.take()
        if op.text == "=":
            expr = self.expression(env)
        elif op.text in ("++", "--"):
            require(variable, Kind.INT, op)
            expr = ir.Operation(Op.WRAP_ADD if op.text == "++" else Op.WRAP_SUB,
                                (variable, ir.Literal(1, Kind.INT)), Kind.INT)
        elif op.text in ("+=", "-=", "*=", "/=", "%="):
            expr = self.binary(Token(op.text[0], op.category, op.line, op.column), variable, self.expression(env))
        else:
            raise error(op, "Expected assignment or increment/decrement.")
        return ir.Assign(variable, require(expr, variable.kind, op), False)

    def block(self, env, result, loop):
        self.expect("{")
        body = []
        while not self.accept("}"):
            if self.accept(";"):
                continue
            body.extend(self.statement(env, result, loop))
            self.separator()
        return tuple(body)

    def for_loop(self, env, result, t):
        scope = env.copy()
        j = self.i
        while self.tokens[j].text not in (";", "{") and self.tokens[j].category != "end":
            j += 1
        if self.tokens[j].text == ";":
            init = () if self.current.text == ";" else (
                self.declaration(scope) if self.is_declaration() else self.update(scope),
            )
            self.expect(";")
            cond = ir.Literal(True, Kind.BOOL) if self.current.text == ";" else require(
                self.expression(scope), Kind.BOOL, t)
            self.expect(";")
            step = None if self.current.text == "{" else self.update(scope)
            body = self.block(scope.copy(), result, True)
            if step:
                body = ir.insert_loop_update(body, step) + (step,)
            return ir.Scope(init + (ir.While(cond, body),))
        cond = ir.Literal(True, Kind.BOOL) if self.current.text == "{" else require(
            self.expression(scope), Kind.BOOL, t)
        return ir.While(cond, self.block(scope, result, True))

    def statement(self, env, result, loop):
        t = self.current
        if t.text == "{":
            return (ir.Scope(self.block(env.copy(), result, loop)),)
        if self.accept("if"):
            cond = require(self.expression(env), Kind.BOOL, t)
            yes = self.block(env.copy(), result, loop)
            other = ()
            if self.accept("else"):
                other = self.statement(env.copy(), result, loop) if self.current.text == "if" else self.block(
                    env.copy(), result, loop)
            return (ir.If(cond, yes, other),)
        if self.accept("for"):
            return (self.for_loop(env, result, t),)
        if self.accept("return"):
            if result is None:
                return (ir.Return(None),)
            return (ir.Return(require(self.expression(env), result, t)),)
        if t.text in ("break", "continue"):
            self.take()
            if not loop:
                raise error(t, f"'{t.text}' must be inside a loop.")
            return (ir.Break() if t.text == "break" else ir.Continue(),)
        if self.accept("fmt"):
            if not self.fmt:
                raise error(t, 'Use import "fmt" before fmt.Println.')
            self.expect(".")
            self.expect("Println")
            self.expect("(")
            return (ir.PrintLine(self.arguments(env)),)
        if self.is_declaration():
            return (self.declaration(env),)
        if t.category == "word" and t.text not in NAMES_RESERVED:
            if self.tokens[self.i + 1].text == "(":
                return (ir.Evaluate(self.atom(env)),)
            return (self.update(env),)
        raise error(t, f"Unsupported Go statement starting with {t.text!r}.")

    def parse(self):
        self.expect("package")
        self.expect("main")
        self.expect(";")
        if self.accept("import"):
            self.expect('"fmt"')
            self.expect(";")
            self.fmt = True
        functions, main = [], None
        while self.current.category != "end":
            self.expect("func")
            name = self.take() if self.current.text == "main" else self.name()
            if name.text in self.functions or (name.text == "main" and main is not None):
                raise error(name, "Duplicate Go function name.")
            self.expect("(")
            params, env = [], {}
            if name.text != "main" and self.current.text != ")":
                while True:
                    p, kind = self.name(), self.kind()
                    if p.text in env or p.text in self.functions or p.text == name.text:
                        raise error(p, "Parameter name conflicts with another name.")
                    params.append(ir.Variable(p.text, kind))
                    env[p.text] = kind
                    if not self.accept(",") or self.current.text == ")":
                        break
            self.expect(")")
            if name.text == "main":
                main = self.block({}, None, False)
            else:
                kind = self.kind()
                self.functions[name.text] = (tuple(params), kind)
                body = self.block(env, kind, False)
                if not guarantees_return(body):
                    raise error(name, "A Go helper must explicitly return on every branch.")
                functions.append(ir.Function(name.text, tuple(params), kind, body))
            self.expect(";")
        if main is None:
            raise error(self.current, "Supply func main().")
        return ir.Program(tuple(functions), main)


def lower(source: str) -> ir.Program:
    return Parser(tokenize(source)).parse()
