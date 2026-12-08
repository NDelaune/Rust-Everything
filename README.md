# Rust Everything

Rust Everything v0.8 converts supported subsets of Python, Java, JavaScript, TypeScript, C, C++, and Go into readable Rust. It reports unsupported constructs rather than guessing. The default converter does not execute your code, call a model, or claim that generated Rust was verified.

Formerly Rust Maker. `rust_everything.py` is the new command; existing `rust_maker.py` commands still work.

**Measured limit:** all seven adapters converted a synthetic **256 KiB** input and produced Rust that compiled and printed the expected result. The CLI rejected one byte over that cap. See the [benchmark, timings, and limitations](docs/SIZE_BENCHMARK.md).

## Open the dashboard

From a downloaded or cloned copy of the latest source, double-click **Start Dashboard.cmd** on Windows or run this in PowerShell or a terminal:

```sh
python dashboard.py --open
```

Use `py` on Windows or `python3` on macOS/Linux if that's your Python 3.11+ command. The terminal prints the local address (normally **http://127.0.0.1:8765/**). Keep that terminal open while you use the dashboard; press Ctrl+C to stop it. If the port is in use, pass `--port 8766`.

The home page opens a separate workspace for each language: Python, JavaScript, TypeScript, Java, C, C++, and Go. Paste code, open a UTF-8 file up to 256 KiB, or load a sample. **Convert to Rust** shows the result alongside the input. You can copy or download Rust, or download a JSON rewrite report. The dashboard only listens on your computer, doesn't save editor text or send it to a model, and doesn't compile or run either language. It supports the same language subsets as the terminal converter.

## Try passing an array or check what needs a rewrite

In PowerShell, from the unzipped Rust-Everything folder:

```powershell
py rust_everything.py examples/array_parameters.py -o array_parameters.rs
py rust_everything.py examples/manual_rewrite_multiple.py --report-only --report migration.json
```

The second command intentionally returns exit code 2: the sample contains an import, a dictionary, and an f-string that need manual attention. Open `migration.json` for the primary blocking line and column, source excerpts, and suggested manual fixes. The report also lists additional independently detected blockers where the source scanner can identify them. The scan is not exhaustive; fix the items and rerun to uncover any blockers that depend on earlier code. Use `--report migration.json` with ordinary conversion if you want the report alongside the Rust. Generated output is not automatically compiled or behavior-tested.

## Optional local Ollama draft

Configure your Ollama server for local-only mode (`OLLAMA_NO_CLOUD=1`), leave it bound to localhost, and choose a locally installed model from `ollama list`. Refer to [Ollama’s local setup FAQ](https://docs.ollama.com/faq). Replace the example model name below with one you have installed. The report and draft must be new files.

```powershell
py rust_everything.py examples/manual_rewrite.py --ollama-model my-local-model:latest --draft-output manual_rewrite.draft.rs --report ollama_report.json
```

Rust Everything tries deterministic conversion first. Only when it is blocked and you provide both flags does it send the selected file (up to 32 KiB) to `127.0.0.1:11434`. It checks the selected model against the local list and does not pull models, follow redirects, use proxies, or contact a cloud endpoint. It cannot verify that the user-controlled service on that port is configured to stay offline. Use only a trusted, local Ollama service with cloud features disabled. The draft is separate, labeled **unverified**, and includes model assumptions and manual rewrites. Rust Everything never runs or compiles it, and deterministic failure still exits with code 2. If Ollama is offline or returns unusable output, the deterministic report remains available.

## Try TypeScript or Go on Windows

Unzip the project, open PowerShell in the Rust-Everything folder, and run:

```powershell
py rust_everything.py examples/inventory.ts -o inventory_ts.rs
py rust_everything.py examples/inventory.go -o inventory_go.rs
rustc --edition=2021 inventory_go.rs -o inventory_go.exe
.\inventory_go.exe
```

## Try C or C++ on Windows

Unzip the project, open PowerShell in the Rust-Everything folder, and run:

```powershell
py rust_everything.py examples/inventory.c -o inventory_c.rs
py rust_everything.py examples/inventory.cpp -o inventory_cpp.rs
rustc --edition=2021 inventory_cpp.rs -o inventory_cpp.exe
.\inventory_cpp.exe
```

## Try a JavaScript file on Windows

Unzip the project, open PowerShell in the Rust-Everything folder, and run:

```powershell
py rust_everything.py examples/inventory.js -o inventory_js.rs
rustc --edition=2021 inventory_js.rs -o inventory_js.exe
.\inventory_js.exe
```

## Try a Java file on Windows

Unzip the project, open PowerShell in the Rust-Everything folder, and run:

```powershell
py rust_everything.py examples/Inventory.java -o inventory_java.rs
rustc --edition=2021 inventory_java.rs -o inventory_java.exe
.\inventory_java.exe
```

To convert your own file, replace `examples/Inventory.java` with its path. Filename extensions select the language: `.ts`, `.mts`, or `.cts` for TypeScript; `.go` for Go; `.c` for C; `.cpp`, `.cc`, `.cxx` or uppercase `.C` for C++; `.js`, `.mjs` or `.cjs` for JavaScript; `.java` for Java; and `.py` for Python. Use `--language typescript`, `--language go`, `--language c`, `--language cpp` (or `c++`), `--language javascript`, `--language java`, or `--language python` to override detection. Without `-o`, Rust Everything prints the result to stdout. It won't overwrite a file.

You need Python 3.11+ to translate, and [Rust](https://doc.rust-lang.org/book/ch01-01-installation.html) to compile the output. The JDK is not required to translate; use JDK 21+ to run the Java comparison tests. On macOS or Linux, use `python3` and write the compiled binary with `-o inventory_java`, then run `./inventory_java`.

## TypeScript and Go subsets

- **TypeScript:** The JavaScript subset with optional `number`, `boolean`, and `string` annotations on locals, parameters, and function results. The translator checks annotations against supported values; it does not run a full TypeScript type checker. Typed local arrays such as `const a: number[] = [2, 4];` work. No TSX, types/interfaces, generics, enums, casts, or imports.
- **Go:** A single `package main` file, calculation helpers defined before use, typed parameters and results, initialized locals, `if/else`, common `for` loops, and output through `fmt.Println`. Uses 64-bit `int`, `bool`, and scalar `string`; no arrays or slices in Go yet. No concurrency, external packages, files or networking, structs, interfaces, multiple returns, or generics.

## Fixed-size collections

Python, JavaScript, TypeScript, Java, C and C++ support **local, nonempty, single-type arrays or lists with indexed reads and simple indexed writes**. No resizing, replacing arrays, new aliases, compound indexed updates, slicing, multidimensional arrays, or returning arrays from functions. A const C/C++ array remains read-only; a JavaScript/TypeScript const binding can still update its elements. Use the declaration and indexing syntax for your language:

- Python: `a = [8, 6, 4]`, `a[-1]`, `len(a)`.
- JavaScript/TypeScript: `const a = [8, 6, 4];`, `a[0]`, `a.length`.
- Java: `int[] a = {8, 6, 4};`, `a[0]`, `a.length`.
- C/C++: `int a[3] = {8, 6, 4};`, `a[0]`. A shorter initializer zero-fills remaining slots.

Generated Rust checks bounds. In JavaScript/TypeScript, an invalid index fails explicitly rather than returning `undefined` on reads or extending the array on writes.

**Function parameters are read-only.** Pass a named supported array or forward an existing array parameter. Rust Everything emits a borrowed slice, not a copy. Python uses `items: list[int]` (also `bool` or `str`); Java uses e.g. `int[] items`; JavaScript infers the element type; TypeScript accepts e.g. `items: number[]`; C and C++ use e.g. `const int items[]`. Functions can index arrays and, where the input language exposes it in this subset, read the length. The same array can be passed to multiple read-only parameters. Writing to an array through a parameter is rejected. Go array parameters are not implemented.


## Supported C and C++ input

- One source file with `int main()` or `int main(void)`, plus optional calculation helpers defined before use. Main may finish normally or use `return 0;`.
- Initialized `int` (signed 32-bit) and `bool` locals, arithmetic, comparisons, assignments, `if/else`, `while`, and simple `for` loops. In C, include `<stdbool.h>` to use `bool`.
- C output through `printf` with a literal format and `%d`, `%i`, `%s`, or `%%`, and through `puts`. C++ also supports simple `std::cout << ...` chains with `std::endl` at the end.
- Integer division truncates toward zero. The generated Rust checks overflow and division by zero rather than attempting to reproduce undefined source behavior.
- Header lines are recognized only for the C and C++ standard headers needed above. Rust Everything does **not** actually open those headers, run a preprocessor, or invoke a native compiler during conversion.

Not supported: pointers and references, variable-length arrays, floating point, interactive input such as `scanf` or `std::cin`, macros, project headers, nonzero exit codes, C structs, C++ classes or templates, or multi-file projects. Unsupported constructs are reported with a line and column. Use valid source as input; this is a subset translator, not a full C or C++ compiler.

## Supported JavaScript input

- Standalone scripts with semicolons, initialized `let` and `const` bindings, and named functions defined before executable code. Each function must have a call site and return the same kind of value on every path for a given set of argument types.
- Decimal numbers, booleans, string literals, basic arithmetic, same-type strict equality, `if/else`, `while`, and simple `for` loops.
- `console.log` with zero or one argument. Numbers use binary64 and preserve division by zero, NaN, and negative zero. The formatter approximates Node's number display; rare round-trip formatting edge cases may differ.

Not supported: array resizing, objects, dynamic coercion, string concatenation, function closures or recursion, modules, browser features, asynchronous code, or Node APIs other than the supported console calls. `.mjs` and `.cjs` are recognized as filenames, not as permission to use module imports or CommonJS APIs.

## Supported Java input

- One standalone class with `public static void main(String[] args)` and optional static helper methods that return a supported type.
- Initialized locals, assignments, `int`, `long`, `boolean`, immutable `String` values, and `System.out.println()` with zero or one argument.
- Base-10 integer arithmetic and comparisons, short-circuit booleans, and basic `if/else`, `while`, and `for (int i = 0; i < n; i++)`-style loops.
- Java integer widths, wraparound, division toward zero, and signed remainder. Divide-by-zero stops the generated Rust program with a panic, not a Java exception object.

Not supported: multi-file Java projects, imports or external libraries, object instances and fields, dynamic arrays, collections, command-line input, floating point, casts, string concatenation, exception handling, or overloaded methods. Unsupported code in the supported grammar is reported with a line and column. This is not a complete Java parser or a Java compiler; use valid Java as input and review the Rust it produces.

## Supported Python input

- Standalone scripts using integers, booleans, and static strings.
- Simple assignments and typed functions with positional arguments and explicit returns.
- Integer arithmetic, comparisons, boolean operations, `if/else`, `while`, and `for ... in range(start, stop)` (step 1 only).
- Positional `print()`, including Python-style capitalization for booleans.
- Ordinary negative integer floor division and remainder when the result fits.

Some valid Python is intentionally unsupported: dynamic lists and dictionaries, imports, file or network operations, third-party libraries, floating point, classes, exceptions, dynamic values, chained comparisons, and names first introduced in a branch or loop and read outside it. Conditions must be booleans, and functions cannot read module globals. Integers must fit signed 64-bit values; generated arithmetic fails on overflow rather than silently wrapping. Passing the translator is not a proof of full behavioral equivalence.

## Verify

```powershell
py -m unittest discover -s tests -v
```

The behavior tests compile trusted fixtures with `rustc`, then compare their output against Python, a JDK, Node.js, or native C/C++ compilers. Java comparisons need both `java` and `rustc` on PATH; JavaScript comparisons need both `node` and `rustc`. C and C++ comparisons use `cc` and `c++`. TypeScript comparisons use Node.js 22.18+ with built-in type stripping; separate translator tests verify annotation errors. Go comparisons use a 64-bit Go toolchain in offline mode. None of those extra compilers or runtimes is needed just to translate. The automated Ollama interface tests use a synthetic local HTTP server. See the separate [live local-model benchmark](docs/LOCAL_MODEL_EVAL.md) for actual model results via a compatibility shim. The test suite does not execute user-submitted code.

## Add another language

A new frontend can reuse the Rust generator. See the [frontend contract](docs/DESIGN.md#adding-a-frontend).
