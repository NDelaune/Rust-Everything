# Rust Everything design notes

**GitHub repository name:** `NDelaune/Rust-Everything`.

The goal is to help people migrate code from several languages into Rust. Start with small, reproducible translations. Compiling the output does not prove that arbitrary source code, library calls or operating-system-specific behavior were translated faithfully.

## Pipeline

```text
Source text → language frontend → typed intermediate representation (IR) → Rust emitter
```

- `rust_everything.py` is the CLI. It reads a bounded UTF-8 file, displays diagnostics, and writes Rust to stdout or a new file. The CLI does not compile or execute submitted source.
- `rustmaker/frontends/python.py` parses Python with the standard AST, checks names, types and control flow, then produces a typed `Program`. Python rules stay here, not in the emitter.
- `rustmaker/frontends/java.py` tokenizes and parses one self-contained Java class, resolves static helper signatures, and lowers to the same typed IR.
- `rustmaker/frontends/javascript.py` parses standalone scripts, enforces stable local types, and specializes supported functions from their argument types. It preserves JavaScript Number arithmetic using binary64 ([ECMAScript Number semantics](https://tc39.es/ecma262/#sec-ecmascript-language-types-number-type)); it does not apply Java integer or Python floor-division rules.
- `rustmaker/frontends/c_family.py` shares one grammar for the overlapping C11 and C++17 subsets and applies language-specific rules for headers, boolean expression types, and output. Checked, truncating division is separate from Java's wrapping operations ([C++ draft: multiplicative operators](https://eel.is/c++draft/expr.mul)). No preprocessor runs and no external files are included during conversion.
- `rustmaker/frontends/javascript.py` also exposes a TypeScript mode. It checks primitive annotations and shares the JavaScript runtime semantics.
- `rustmaker/frontends/go.py` handles the standalone Go subset, including newline semicolon insertion, 64-bit wrapping integer operations, and checked compile-time constants.
- `rustmaker/ir.py` defines the common types, expressions, statements, and program shape. It contains no Python AST nodes or formatted Rust fragments.
- `rustmaker/backends/rust.py` turns that common program into Rust. It handles identifier escaping, type names, formatting and any needed runtime helpers without calling a source-language frontend.
- `rustmaker.translate` connects the stages using a registry. Its default registry contains Python, Java, JavaScript, TypeScript, C, C++, and Go.

## Adding a frontend

1. Write a function with the signature `lower(source: str) -> ir.Program`. Parse and validate the source without running it. Report unsupported input with `TranslationError(message, line=..., column=...)`.
2. Produce **well-typed IR**. Do symbol resolution, type checking, and return/loop validation in the frontend. Assignments explicitly say whether to declare or update a variable. Bounds for range loops are evaluated once and the stop value is exclusive. Keep identifiers consistent across each declaration and reference.
3. Preserve the source language's semantics. The IR distinguishes 32-bit and 64-bit signed integers, widening, checked and wrapping arithmetic, and floor versus truncating division. Python uses the original checked 64-bit operations and floor division. Java's separate wrapping and truncating operations preserve its integer rules ([Java Language Specification, expressions](https://docs.oracle.com/javase/specs/jls/se21/html/jls-15.html#jls-15.17)). If a source construct differs, add an explicit IR operation with an emitter implementation or reject it with a diagnostic. Don't reinterpret it as a superficially similar operation. Use the appropriate boolean display style when lowering print-like statements.
4. Test via the Python API before adding the language to the CLI. For an example, see `demo_frontend` in `tests/test_pipeline.py`. An embedding app can pass a registry with both its adapter and the default adapter:

   ```python
   from rustmaker import DEFAULT_FRONTENDS, translate

   rust = translate(source, language="example",
                    frontends={**DEFAULT_FRONTENDS, "example": lower})
   ```

5. Test both directions of the contract: assert the frontend produces the expected IR, then compile and compare output from trusted fixtures. Include invalid or unsupported inputs; the frontend should flag them rather than emitting speculative code.

## Collections

The IR has explicit fixed-size array, length, and indexing nodes. Frontends choose whether negative indices count from the end, and whether indices are signed integers or whole JavaScript Numbers. Indexed stores stage the index and right side in the source language’s evaluation order before checking the bound and changing the local array. Read-only parameters lower to borrowed slices; fixed-size locals are borrowed at the call site and existing slices can be forwarded. Callees cannot mutate or return these references. Whole-array replacement, alias declarations, and resizing remain unsupported.

## Migration report and local draft fallback

- `rustmaker/migration.py` builds a JSON report anchored to the first translation blocker, with separately labeled independently detected blockers where the source scanner can find them. Supported/generated status leaves compilation and behavior checks unset. The scan is neither exhaustive nor a multi-file inventory.
- `rustmaker/ollama.py` has a separate, opt-in client for [Ollama's structured response API](https://docs.ollama.com/api/generate). The client has a fixed loopback destination, explicit model selection, no redirects, short bounded inputs and responses, no tool or execution path, and separate draft output. The operator must run a trusted daemon with cloud disabled. Model responses are untrusted, are checked for required structure, and remain unverified even when the server returns a complete draft.

## Recommended next steps

1. Compare a larger coding model against the small local benchmark.
2. Expand the rewrite report’s detection rules without sacrificing precision.
3. Model mutable parameters and aliasing explicitly before supporting writes through borrowed arrays.

Do not advertise a new CLI language until its adapter is implemented and tested.
