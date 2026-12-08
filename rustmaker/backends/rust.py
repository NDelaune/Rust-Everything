"""Emit Rust from typed IR. Does not import a parser or frontend."""
import math
import re

from .. import ir
from ..ir import Kind, Op

RUST_TYPES = {Kind.NUMBER: "f64", Kind.I32: "i32", Kind.INT: "i64", Kind.BOOL: "bool", Kind.STR: "&'static str"}
CHECKED = {Op.ADD: "checked_add", Op.SUB: "checked_sub", Op.MUL: "checked_mul"}
WRAPPING = {Op.WRAP_ADD: "wrapping_add", Op.WRAP_SUB: "wrapping_sub", Op.WRAP_MUL: "wrapping_mul",
            Op.TRUNC_DIV: "wrapping_div", Op.TRUNC_MOD: "wrapping_rem"}
FLOAT_BINARY = {Op.FLOAT_ADD: "+", Op.FLOAT_SUB: "-", Op.FLOAT_MUL: "*",
                Op.FLOAT_DIV: "/", Op.FLOAT_REM: "%"}
COMPARISONS = {Op.EQ, Op.NE, Op.LT, Op.LE, Op.GT, Op.GE}
SAFE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")

def rust_type(kind):
    if isinstance(kind, ir.ArrayParam):
        return f"&[{RUST_TYPES[kind.element]}]"
    if isinstance(kind, ir.ArrayKind):
        return f"[{RUST_TYPES[kind.element]}; {kind.length}]"
    return RUST_TYPES[kind]


HELPERS = {
    "index_zero": """fn rm_index_zero(index: i64, len: usize) -> usize {
    let slot = usize::try_from(index).expect("negative or unrepresentable array index");
    assert!(slot < len, "array index out of bounds");
    slot
}""",
    "index_from_end": """fn rm_index_from_end(index: i64, len: usize) -> usize {
    rm_index_zero(if index < 0 { index + len as i64 } else { index }, len)
}""",
    "index_number": """fn rm_index_number(index: f64, len: usize) -> usize {
    assert!(index >= 0.0 && index < len as f64 && index.fract() == 0.0,
            "array index must be an in-range whole number");
    index as usize
}""",
    "js_number": """fn rm_console_number(value: f64) -> String {
    if value.is_nan() { return String::from("NaN"); }
    if value == f64::INFINITY { return String::from("Infinity"); }
    if value == f64::NEG_INFINITY { return String::from("-Infinity"); }
    if value == 0.0 && value.is_sign_negative() { return String::from("-0"); }
    let magnitude = value.abs();
    if magnitude != 0.0 && !(1e-6..1e21).contains(&magnitude) {
        let raw = format!("{:e}", value);
        if let Some((mantissa, exponent)) = raw.split_once('e') {
            if !exponent.starts_with('-') { return format!("{mantissa}e+{exponent}"); }
        }
        return raw;
    }
    value.to_string()
}""",
    "div": """fn rm_floor_div(a: i64, b: i64) -> i64 {
    let q = a.checked_div(b).expect("division by zero or integer overflow");
    let r = a % b;
    if r != 0 && (r < 0) != (b < 0) { q - 1 } else { q }
}""",
    "mod": """fn rm_mod(a: i64, b: i64) -> i64 {
    if a == i64::MIN && b == -1 { return 0; }
    let r = a.checked_rem(b).expect("modulo by zero");
    if r != 0 && (r < 0) != (b < 0) { r + b } else { r }
}""",
}



def identifier(prefix, name):
    # Encode punctuation and Unicode injectively for frontends with different
    # identifier rules; reserve the encoding prefix to avoid name collisions.
    if not SAFE_NAME.fullmatch(name) or name.startswith("rm_encoded_"):
        name = "rm_encoded_" + name.encode("utf-8", "surrogatepass").hex()
    return prefix + name


def rust_string(value):
    escapes = {'"': r'\"', "\\": r"\\", "\n": r"\n", "\r": r"\r", "\t": r"\t"}
    return '"' + "".join(
        escapes.get(ch, f"\\u{{{ord(ch):x}}}" if ord(ch) < 32 or ord(ch) == 127 else ch)
        for ch in value
    ) + '"'


class Emitter:
    def __init__(self):
        self.helpers = set()
        self.serial = 0

    def checked_index(self, node, index):
        array = self.expression(node.array)
        if node.mode is ir.IndexMode.NUMBER:
            helper = "index_number"
        else:
            helper = "index_from_end" if node.mode is ir.IndexMode.FROM_END else "index_zero"
            self.helpers.add("index_zero")
            if node.index.kind is Kind.I32:
                index = f"i64::from({index})"
        self.helpers.add(helper)
        return f"rm_{helper}({index}, {array}.len())"

    def expression(self, node):
        if isinstance(node, ir.ArrayRef):
            var = self.expression(node.array)
            return var if isinstance(node.array.kind, ir.ArrayParam) else f"&{var}"
        if isinstance(node, ir.ArrayLiteral):
            return "[" + ", ".join(self.expression(v) for v in node.values) + "]"
        if isinstance(node, ir.Length):
            return f"({self.expression(node.array)}.len() as {rust_type(node.kind)})"
        if isinstance(node, ir.Index):
            checked = self.checked_index(node, self.expression(node.index))
            return f"{self.expression(node.array)}[{checked}]"
        if isinstance(node, ir.Literal):
            if node.kind in (Kind.I32, Kind.INT):
                name = RUST_TYPES[node.kind]
                limit = -(2**(31 if node.kind is Kind.I32 else 63))
                return f"{name}::MIN" if node.value == limit else f"{node.value}_{name}"
            if node.kind is Kind.NUMBER:
                if math.isinf(node.value):
                    return "f64::NEG_INFINITY" if node.value < 0 else "f64::INFINITY"
                if math.isnan(node.value):
                    return "f64::NAN"
                return f"{node.value!r}_f64"
            if node.kind is Kind.BOOL:
                return "true" if node.value else "false"
            if node.kind is Kind.STR:
                return rust_string(node.value)
        if isinstance(node, ir.Variable):
            return identifier("p_", node.name)
        if isinstance(node, ir.Call):
            args = ", ".join(self.expression(a) for a in node.args)
            return f'{identifier("f_", node.function)}({args})'
        if isinstance(node, ir.Operation):
            op = node.op
            args = tuple(self.expression(a) for a in node.args)
            if op in CHECKED:
                return f'({args[0]}).{CHECKED[op]}({args[1]}).expect("integer overflow")'
            if op in FLOAT_BINARY:
                return f"({args[0]} {FLOAT_BINARY[op]} {args[1]})"
            if op is Op.FLOAT_NEG:
                return f"-({args[0]})"
            if op in (Op.CHECKED_TRUNC_DIV, Op.CHECKED_TRUNC_MOD):
                method = "checked_div" if op is Op.CHECKED_TRUNC_DIV else "checked_rem"
                return f'({args[0]}).{method}({args[1]}).expect("zero divisor or integer overflow")'
            if op is Op.BOOL_TO_I32:
                return f"i32::from({args[0]})"
            if op in WRAPPING:
                return f"({args[0]}).{WRAPPING[op]}({args[1]})"
            if op is Op.WRAP_NEG:
                return f"({args[0]}).wrapping_neg()"
            if op is Op.WIDEN:
                return f"i64::from({args[0]})"
            if op in (Op.FLOOR_DIV, Op.FLOOR_MOD):
                key, function = ("div", "rm_floor_div") if op is Op.FLOOR_DIV else ("mod", "rm_mod")
                self.helpers.add(key)
                return f"{function}({', '.join(args)})"
            if op is Op.POS:
                return args[0]
            if op is Op.NEG:
                return f'({args[0]}).checked_neg().expect("integer overflow")'
            if op is Op.NOT:
                return f"!({args[0]})"
            if op in (Op.AND, Op.OR):
                sep = " && " if op is Op.AND else " || "
                return "(" + sep.join(args) + ")"
            if op in COMPARISONS:
                return f"({args[0]} {op.value} {args[1]})"
        raise TypeError(f"Unsupported IR expression: {node!r}")

    @staticmethod
    def assign(target, value, declare):
        name = identifier("p_", target.name)
        slot = f"let mut {name}: {rust_type(target.kind)}" if declare else name
        return f"{slot} = {value};"

    def block(self, body, depth):
        lines = []
        pad = "    " * depth
        for stmt in body:
            if isinstance(stmt, ir.Assign):
                line = self.assign(stmt.target, self.expression(stmt.value), stmt.declare)
            elif isinstance(stmt, ir.SetIndex):
                # Capture once, in source order. The source array is a local
                # and cannot be aliased or rebound while evaluating either side.
                idx = f"let rm_slot = {self.expression(stmt.target.index)};"
                val = f"let rm_value = {self.expression(stmt.value)};"
                lines.append(pad + "{")
                for part in ((val, idx) if stmt.rhs_first else (idx, val)):
                    lines.append(pad + "    " + part)
                bound = self.checked_index(stmt.target, "rm_slot")
                array = self.expression(stmt.target.array)
                lines.append(pad + f"    let rm_checked_slot = {bound};")
                lines.append(pad + f"    {array}[rm_checked_slot] = rm_value;")
                line = "}"
            elif isinstance(stmt, ir.Evaluate):
                line = self.expression(stmt.value) + ";"
            elif isinstance(stmt, ir.Write):
                fmt, args = [], []
                for part in stmt.parts:
                    if isinstance(part, str):
                        fmt.append(part.replace("{", "{{").replace("}", "}}"))
                    else:
                        fmt.append("{}")
                        args.append(self.expression(part))
                line = f"print!({rust_string(''.join(fmt))}" + (", " + ", ".join(args) if args else "") + ");"
            elif isinstance(stmt, ir.Flush):
                line = 'std::io::Write::flush(&mut std::io::stdout()).expect("stdout flush failed");'
            elif isinstance(stmt, ir.PrintLine):
                args = []
                for arg in stmt.values:
                    code = self.expression(arg)
                    if arg.kind is Kind.BOOL and stmt.boolean_text is ir.BooleanText.TITLE:
                        code = f'if {code} {{ "True" }} else {{ "False" }}'
                    if arg.kind is Kind.NUMBER and stmt.number_text is ir.NumberText.JS_CONSOLE:
                        self.helpers.add("js_number")
                        code = f"rm_console_number({code})"
                    args.append(code)
                fmt = " ".join(["{}"] * len(args))
                line = f'println!("{fmt}"' + (", " + ", ".join(args) if args else "") + ");"
            elif isinstance(stmt, ir.If):
                lines.append(pad + f"if {self.expression(stmt.condition)} {{")
                lines.extend(self.block(stmt.then_body, depth + 1))
                if stmt.else_body:
                    lines.append(pad + "} else {")
                    lines.extend(self.block(stmt.else_body, depth + 1))
                line = "}"
            elif isinstance(stmt, ir.While):
                lines.append(pad + f"while {self.expression(stmt.condition)} {{")
                lines.extend(self.block(stmt.body, depth + 1))
                line = "}"
            elif isinstance(stmt, ir.RangeLoop):
                start, stop = self.expression(stmt.start), self.expression(stmt.stop)
                self.serial += 1
                itr = f"rm_iter_{self.serial}"
                lines.append(pad + f"for {itr} in ({start})..({stop}) {{")
                lines.append(pad + "    " + self.assign(stmt.target, itr, stmt.declare))
                lines.extend(self.block(stmt.body, depth + 1))
                line = "}"
            elif isinstance(stmt, ir.Return):
                line = "return;" if stmt.value is None else "return " + self.expression(stmt.value) + ";"
            elif isinstance(stmt, ir.Scope):
                lines.append(pad + "{")
                lines.extend(self.block(stmt.body, depth + 1))
                line = "}"
            elif isinstance(stmt, ir.Break):
                line = "break;"
            elif isinstance(stmt, ir.Continue):
                line = "continue;"
            else:
                raise TypeError(f"Unsupported IR statement: {stmt!r}")
            lines.append(pad + line)
        return lines

    def program(self, program):
        generated = []
        for fn in program.functions:
            params = ", ".join(
                ("" if isinstance(p.kind, ir.ArrayParam) else "mut ")
                + f'{identifier("p_", p.name)}: {rust_type(p.kind)}'
                for p in fn.params
            )
            name = identifier("f_", fn.name)
            generated.extend([f"fn {name}({params}) -> {rust_type(fn.result)} {{",
                              *self.block(fn.body, 1), "}", ""])
        generated.extend(["fn main() {", *self.block(program.main, 1), "}"])
        helpers = [HELPERS[k] + "\n" for k in sorted(self.helpers)]
        return "\n".join(["// Generated by Rust Everything v0.8 (review before using).",
                           "#![allow(unused_mut, unused_variables, unused_assignments, unused_parens)]",
                           "", *helpers, *generated, ""])


def emit(program: ir.Program) -> str:
    return Emitter().program(program)
