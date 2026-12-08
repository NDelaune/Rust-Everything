"""Typed, source-language-neutral contract between frontends and backends."""
from dataclasses import dataclass
from enum import Enum
from typing import TypeAlias


class Kind(str, Enum):
    I32 = "i32"       # Signed 32-bit integer
    INT = "int"       # Signed 64-bit integer
    NUMBER = "number" # IEEE 754 binary64
    BOOL = "bool"
    STR = "str"       # Immutable, static Unicode string

    def __str__(self):
        return self.value


@dataclass(frozen=True)
class ArrayKind:
    element: Kind
    length: int

    def __str__(self):
        return f"[{self.element}; {self.length}]"


@dataclass(frozen=True)
class ArrayParam:
    element: Kind

    def __str__(self):
        return f"read-only {self.element} array"


def is_array(kind):
    return isinstance(kind, (ArrayKind, ArrayParam))


class IndexMode(Enum):
    ZERO_BASED = "zero_based"
    FROM_END = "from_end"
    NUMBER = "number"


class Op(Enum):
    ADD = "+"
    SUB = "-"
    MUL = "*"
    FLOOR_DIV = "floor_div"   # Rounds toward negative infinity
    FLOOR_MOD = "floor_mod"   # Remainder follows the divisor's sign
    WRAP_ADD = "wrap_add"
    WRAP_SUB = "wrap_sub"
    WRAP_MUL = "wrap_mul"
    WRAP_NEG = "wrap_neg"
    CHECKED_TRUNC_DIV = "checked_trunc_div"
    CHECKED_TRUNC_MOD = "checked_trunc_mod"
    BOOL_TO_I32 = "bool_to_i32"
    TRUNC_DIV = "trunc_div"   # Toward zero, with wrapping signed overflow
    TRUNC_MOD = "trunc_mod"   # Remainder follows dividend, not divisor
    WIDEN = "widen_i32_to_i64"
    FLOAT_ADD = "float_add"
    FLOAT_SUB = "float_sub"
    FLOAT_MUL = "float_mul"
    FLOAT_DIV = "float_div"
    FLOAT_REM = "float_rem"
    FLOAT_NEG = "float_neg"
    POS = "pos"
    NEG = "neg"
    NOT = "not"
    AND = "and"
    OR = "or"
    EQ = "=="
    NE = "!="
    LT = "<"
    LE = "<="
    GT = ">"
    GE = ">="


@dataclass(frozen=True)
class Literal:
    value: int | float | bool | str
    kind: Kind


@dataclass(frozen=True)
class Variable:
    name: str
    kind: Kind | ArrayKind | ArrayParam


@dataclass(frozen=True)
class Operation:
    op: Op
    args: tuple["Expr", ...]
    kind: Kind


@dataclass(frozen=True)
class Call:
    function: str
    args: tuple["Expr", ...]
    kind: Kind


@dataclass(frozen=True)
class ArrayLiteral:
    values: tuple["Expr", ...]
    kind: ArrayKind


@dataclass(frozen=True)
class Index:
    array: Variable
    index: "Expr"
    mode: IndexMode

    @property
    def kind(self) -> Kind:
        return self.array.kind.element


@dataclass(frozen=True)
class Length:
    array: Variable
    kind: Kind


@dataclass(frozen=True)
class ArrayRef:
    array: Variable

    @property
    def kind(self) -> ArrayParam:
        return ArrayParam(self.array.kind.element)


Expr: TypeAlias = Literal | Variable | Operation | Call | ArrayLiteral | Index | Length | ArrayRef


@dataclass(frozen=True)
class Assign:
    target: Variable
    value: Expr
    declare: bool


@dataclass(frozen=True)
class SetIndex:
    target: Index
    value: Expr
    rhs_first: bool = False


class BooleanText(Enum):
    LOWER = "lower"
    TITLE = "title"


class NumberText(Enum):
    DEFAULT = "default"
    JS_CONSOLE = "js_console"


@dataclass(frozen=True)
class PrintLine:
    values: tuple[Expr, ...]
    boolean_text: BooleanText = BooleanText.LOWER
    number_text: NumberText = NumberText.DEFAULT


@dataclass(frozen=True)
class Write:
    """Write the given text and formatted values with no implicit separator."""
    parts: tuple[str | Expr, ...]


@dataclass(frozen=True)
class Flush:
    pass


@dataclass(frozen=True)
class Evaluate:
    value: Expr


@dataclass(frozen=True)
class If:
    condition: Expr
    then_body: "Body"
    else_body: "Body" = ()


@dataclass(frozen=True)
class While:
    condition: Expr
    body: "Body"


@dataclass(frozen=True)
class RangeLoop:
    """An ascending, unit-step interval with an exclusive upper bound."""
    target: Variable
    declare: bool
    start: Expr
    stop: Expr
    body: "Body"


@dataclass(frozen=True)
class Return:
    value: Expr | None


@dataclass(frozen=True)
class Scope:
    body: "Body"


@dataclass(frozen=True)
class Break:
    pass


@dataclass(frozen=True)
class Continue:
    pass


Stmt: TypeAlias = Assign | SetIndex | PrintLine | Write | Flush | Evaluate | If | While | RangeLoop | Return | Scope | Break | Continue
Body: TypeAlias = tuple[Stmt, ...]


@dataclass(frozen=True)
class Function:
    name: str
    params: tuple[Variable, ...]
    result: Kind
    body: Body


@dataclass(frozen=True)
class Program:
    functions: tuple[Function, ...]
    main: Body


def insert_loop_update(body, update):
    """A continue targeting this for-loop must still execute its update."""
    result = []
    for s in body:
        if isinstance(s, Continue):
            result.extend((update, s))
        elif isinstance(s, If):
            result.append(If(s.condition, insert_loop_update(s.then_body, update),
                                insert_loop_update(s.else_body, update)))
        elif isinstance(s, Scope):
            result.append(Scope(insert_loop_update(s.body, update)))
        else:
            # Any nested loop owns its own continue.
            result.append(s)
    return tuple(result)
