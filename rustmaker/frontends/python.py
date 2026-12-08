"""Lower the supported Python AST subset to typed IR, without executing it."""
import ast
import re

from .. import ir
from ..diagnostics import TranslationError
from ..ir import Kind, Op

ID = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
I64_MIN, I64_MAX = -(2**63), 2**63 - 1
ANNOTATIONS = {kind.value: kind for kind in (Kind.INT, Kind.BOOL, Kind.STR)}
BINARY = {ast.Add: Op.ADD, ast.Sub: Op.SUB, ast.Mult: Op.MUL,
          ast.FloorDiv: Op.FLOOR_DIV, ast.Mod: Op.FLOOR_MOD}
COMPARE = {ast.Eq: Op.EQ, ast.NotEq: Op.NE, ast.Lt: Op.LT,
           ast.LtE: Op.LE, ast.Gt: Op.GT, ast.GtE: Op.GE}
UNARY = {ast.UAdd: Op.POS, ast.USub: Op.NEG, ast.Not: Op.NOT}


def error(node, message):
    return TranslationError(message, line=getattr(node, "lineno", 1),
                            column=getattr(node, "col_offset", 0) + 1)


def body_without_docstring(body):
    if (body and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)):
        return body[1:]
    return body


def returns(body):
    return any(isinstance(n, ast.Return) or
               (isinstance(n, ast.If) and returns(n.body) and returns(n.orelse))
               for n in body)


class Lowerer:
    def __init__(self):
        self.functions = {}

    @staticmethod
    def annotation(node, parent, *, arrays=False):
        if (arrays and isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name)
                and node.value.id == "list" and isinstance(node.slice, ast.Name)
                and node.slice.id in ANNOTATIONS):
            return ir.ArrayParam(ANNOTATIONS[node.slice.id])
        if isinstance(node, ast.Name) and node.id in ANNOTATIONS:
            return ANNOTATIONS[node.id]
        raise error(node or parent, "Use an int, bool, or str annotation.")

    def binding(self, name, node):
        if not ID.fullmatch(name):
            raise error(node, "Use an ASCII identifier for this version.")
        if name in {"print", "range", "int", "bool", "str", "list"} or name in self.functions:
            raise error(node, f"Cannot reassign built-in or function name '{name}'.")

    def signature(self, f):
        self.binding(f.name, f)
        args = f.args
        if (f.decorator_list or getattr(f, "type_params", []) or args.posonlyargs
                or args.vararg or args.kwarg or args.kwonlyargs or args.defaults):
            raise error(f, "Use a plain function with typed positional parameters and no defaults.")
        if len({a.arg for a in args.args}) != len(args.args):
            raise error(f, "Function parameter names must be unique.")
        return tuple(self.annotation(a.annotation, a, arrays=True) for a in args.args), self.annotation(f.returns, f)

    @staticmethod
    def require(expr, kind, node):
        if expr.kind != kind:
            raise error(node, f"Expected {kind}, found {expr.kind}.")
        return expr

    def arithmetic(self, left, op, right, node):
        self.require(left, Kind.INT, node)
        self.require(right, Kind.INT, node)
        if type(op) not in BINARY:
            raise error(node, "Supported integer operators are +, -, *, // and %.")
        return ir.Operation(BINARY[type(op)], (left, right), Kind.INT)

    def expression(self, node, env):
        if isinstance(node, ast.Constant):
            value = node.value
            if type(value) is bool:
                return ir.Literal(value, Kind.BOOL)
            if type(value) is int:
                if not I64_MIN <= value <= I64_MAX:
                    raise error(node, "Integer literal is outside the supported signed 64-bit range.")
                return ir.Literal(value, Kind.INT)
            if type(value) is str:
                if any(0xD800 <= ord(ch) < 0xE000 for ch in value):
                    raise error(node, "Strings cannot contain unpaired Unicode surrogates.")
                return ir.Literal(value, Kind.STR)
            raise error(node, "This version supports int, bool, and string literals.")
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name):
            name = node.value.id
            if not ir.is_array(env.get(name)):
                raise error(node, "Index a named, fixed-size list.")
            index = self.require(self.expression(node.slice, env), Kind.INT, node.slice)
            return ir.Index(ir.Variable(name, env[name]), index, ir.IndexMode.FROM_END)
        if isinstance(node, ast.Name):
            if node.id not in env:
                raise error(node, f"'{node.id}' is not defined in this block.")
            if ir.is_array(env[node.id]):
                raise error(node, "Read a list through list[index] or len(list); aliases are unsupported.")
            return ir.Variable(node.id, env[node.id])
        if isinstance(node, ast.BinOp):
            return self.arithmetic(self.expression(node.left, env), node.op,
                                   self.expression(node.right, env), node)
        if isinstance(node, ast.UnaryOp):
            if (isinstance(node.op, ast.USub) and isinstance(node.operand, ast.Constant)
                    and type(node.operand.value) is int and node.operand.value == 2**63):
                return ir.Literal(I64_MIN, Kind.INT)
            op = UNARY.get(type(node.op))
            if op is None:
                raise error(node, "Supported unary operators are +, - and not.")
            kind = Kind.BOOL if op is Op.NOT else Kind.INT
            value = self.require(self.expression(node.operand, env), kind, node)
            return ir.Operation(op, (value,), kind)
        if isinstance(node, ast.BoolOp):
            op = Op.AND if isinstance(node.op, ast.And) else Op.OR
            args = tuple(self.require(self.expression(v, env), Kind.BOOL, v) for v in node.values)
            return ir.Operation(op, args, Kind.BOOL)
        if isinstance(node, ast.Compare):
            if len(node.ops) != 1 or type(node.ops[0]) not in COMPARE:
                raise error(node, "Use a single ==, !=, <, <=, > or >= comparison.")
            a, b = self.expression(node.left, env), self.expression(node.comparators[0], env)
            self.require(b, a.kind, node)
            op = COMPARE[type(node.ops[0])]
            if op not in (Op.EQ, Op.NE):
                self.require(a, Kind.INT, node)
            return ir.Operation(op, (a, b), Kind.BOOL)
        if isinstance(node, ast.Call):
            if (isinstance(node.func, ast.Name) and node.func.id == "len"
                    and "len" not in self.functions and "len" not in env and not node.keywords
                    and len(node.args) == 1 and isinstance(node.args[0], ast.Name)
                    and ir.is_array(env.get(node.args[0].id))):
                name = node.args[0].id
                return ir.Length(ir.Variable(name, env[name]), Kind.INT)
            if not isinstance(node.func, ast.Name) or node.keywords or node.func.id not in self.functions:
                raise error(node, "Only positional calls to functions defined in this file are supported here.")
            params, kind = self.functions[node.func.id]
            if len(params) != len(node.args):
                raise error(node, "The number of arguments does not match the function.")
            args = tuple(self.require(self.argument(a, env, t), t, a) for a, t in zip(node.args, params))
            return ir.Call(node.func.id, args, kind)
        raise error(node, f"Unsupported expression: {type(node).__name__}.")

    def argument(self, arg, env, kind):
        if isinstance(kind, ir.ArrayParam):
            if isinstance(arg, ast.Name) and ir.is_array(env.get(arg.id)):
                return ir.ArrayRef(ir.Variable(arg.id, env[arg.id]))
            raise error(arg, "Pass a named local list or an existing read-only list parameter.")
        return self.expression(arg, env)

    def bind(self, target, kind, env, node):
        if not isinstance(target, ast.Name):
            raise error(target, "Assign to one simple variable name.")
        self.binding(target.id, target)
        expected = env.get(target.id, kind)
        if expected != kind:
            raise error(node, f"Expected {expected}, found {kind}.")
        declare = target.id not in env
        env[target.id] = kind
        return ir.Variable(target.id, kind), declare

    def assignment(self, target, value, env, node, annotation=None):
        if isinstance(target, ast.Subscript):
            slot = self.expression(target, env)
            if not isinstance(slot, ir.Index):
                raise error(target, "Assign an element of a named, fixed-size list.")
            if isinstance(slot.array.kind, ir.ArrayParam):
                raise error(target, "Array parameters are read-only in this subset.")
            return ir.SetIndex(slot, self.require(value, slot.kind, node), rhs_first=True)
        if isinstance(target, ast.Name) and ir.is_array(env.get(target.id)):
            raise error(node, "List bindings cannot be replaced; write an existing element by index.")
        if annotation is not None:
            self.require(value, self.annotation(annotation, node), node)
        var, declare = self.bind(target, value.kind, env, node)
        return ir.Assign(var, value, declare)

    def initializer(self, node, env):
        if not isinstance(node, ast.List):
            return self.expression(node, env)
        if not node.elts:
            raise error(node, "Use a nonempty, fixed-size list literal.")
        values = tuple(self.expression(v, env) for v in node.elts)
        for value, at in zip(values, node.elts):
            self.require(value, values[0].kind, at)
        return ir.ArrayLiteral(values, ir.ArrayKind(values[0].kind, len(values)))

    def block(self, body, env, *, result=None, loop=False):
        items = []
        for n in body:
            if isinstance(n, ast.Assign) and len(n.targets) == 1:
                item = self.assignment(n.targets[0], self.initializer(n.value, env), env, n)
            elif isinstance(n, ast.AnnAssign) and n.value is not None:
                item = self.assignment(n.target, self.expression(n.value, env), env, n, n.annotation)
            elif isinstance(n, ast.AugAssign):
                if isinstance(n.target, ast.Subscript):
                    raise error(n, "Use a simple indexed assignment, not a compound update.")
                value = self.arithmetic(self.expression(n.target, env), n.op, self.expression(n.value, env), n)
                item = self.assignment(n.target, value, env, n)
            elif isinstance(n, ast.Expr) and isinstance(n.value, ast.Call):
                c = n.value
                if isinstance(c.func, ast.Name) and c.func.id == "print":
                    if c.keywords:
                        raise error(c, "print() only accepts positional arguments in this version.")
                    item = ir.PrintLine(tuple(self.expression(a, env) for a in c.args), ir.BooleanText.TITLE)
                else:
                    item = ir.Evaluate(self.expression(c, env))
            elif isinstance(n, ast.If):
                condition = self.require(self.expression(n.test, env), Kind.BOOL, n.test)
                item = ir.If(condition, self.block(n.body, env.copy(), result=result, loop=loop),
                             self.block(n.orelse, env.copy(), result=result, loop=loop))
            elif isinstance(n, ast.While) and not n.orelse:
                condition = self.require(self.expression(n.test, env), Kind.BOOL, n.test)
                item = ir.While(condition, self.block(n.body, env.copy(), result=result, loop=True))
            elif isinstance(n, ast.For):
                c = n.iter
                if (n.orelse or not isinstance(n.target, ast.Name) or not isinstance(c, ast.Call)
                        or not isinstance(c.func, ast.Name) or c.func.id != "range"
                        or c.keywords or len(c.args) not in (1, 2)):
                    raise error(n, "Use for name in range(stop) or range(start, stop), without else.")
                args = tuple(self.require(self.expression(a, env), Kind.INT, a) for a in c.args)
                start, stop = (ir.Literal(0, Kind.INT), args[0]) if len(args) == 1 else args
                scope = env.copy()
                var, declare = self.bind(n.target, Kind.INT, scope, n)
                item = ir.RangeLoop(var, declare, start, stop, self.block(n.body, scope, result=result, loop=True))
            elif isinstance(n, ast.Return) and result is not None and n.value is not None:
                item = ir.Return(self.require(self.expression(n.value, env), result, n))
            elif isinstance(n, (ast.Break, ast.Continue)) and loop:
                item = ir.Break() if isinstance(n, ast.Break) else ir.Continue()
            elif isinstance(n, ast.Pass):
                continue
            else:
                raise error(n, f"Unsupported statement: {type(n).__name__}.")
            items.append(item)
        return tuple(items)

    def lower(self, tree):
        defs, top = [], []
        for n in body_without_docstring(tree.body):
            if isinstance(n, ast.FunctionDef):
                if top:
                    raise error(n, "Define functions before executable top-level statements.")
                self.functions[n.name] = self.signature(n)
                defs.append(n)
            else:
                top.append(n)
        functions = []
        for f in defs:
            types, result = self.functions[f.name]
            for a in f.args.args:
                self.binding(a.arg, a)
            params = tuple(ir.Variable(a.arg, t) for a, t in zip(f.args.args, types))
            if not returns(f.body):
                raise error(f, "A typed function must explicitly return on every branch.")
            env = {p.name: p.kind for p in params}
            functions.append(ir.Function(f.name, params, result,
                                         self.block(body_without_docstring(f.body), env, result=result)))
        return ir.Program(tuple(functions), self.block(top, {}))


def lower(source: str) -> ir.Program:
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        raise TranslationError(exc.msg, line=exc.lineno or 1, column=exc.offset or 1) from exc
    return Lowerer().lower(tree)
