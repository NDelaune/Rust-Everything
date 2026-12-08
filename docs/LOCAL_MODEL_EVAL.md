# First live local-model benchmark

This benchmark ran before Rust Maker was renamed to Rust Everything. The old command shown below remains compatible.

A small coding model successfully returned drafts through Rust Maker. None compiled without edits, so the benchmark does **not** establish behavior equivalence.

## Setup

- Model: [Qwen2.5-Coder-0.5B-Instruct, GGUF Q4_K_M](https://huggingface.co/Qwen/Qwen2.5-Coder-0.5B-Instruct-GGUF/tree/ebb2015119c907b064c512bf053e945850b5875f). Weights were pinned to the linked revision and verified against SHA-256 `1d9614638d18024d0fbb36575a15f1302a3adf044df10345688ec4f6e1c4ff32`.
- Runtime: [llama.cpp CPU build b13056](https://github.com/ggml-org/llama.cpp/releases/tag/b13056), pinned and verified against the release checksum. CPU only, four threads, temperature zero, seed 1 and a 500-token cap. A temporary loopback shim exposed the two Ollama-shaped endpoints Rust Maker uses, forwarding the structured request to the live llama.cpp server on a second loopback port.
- This tested the actual Rust Maker CLI and real local model inference. It was **not** an end-to-end check against a native Ollama installation. No external inference provider, private code, or user device was used.
- The [synthetic fixtures](../tests/fixtures/local_model/) deliberately contain unsupported Python constructs. Their expected outputs were confirmed by running the hand-written originals. After reviewing every returned draft for unexpected behavior, the drafts were compiled with `rustc --edition=2021` without Cargo or dependencies. No model draft was run because none compiled.

## Results

Each Rust Maker call used the equivalent of:

```powershell
py rust_maker.py tests/fixtures/local_model/stock_lookup.py --ollama-model qwen2.5-coder:0.5b-local --draft-output stock_lookup.draft.rs --report stock_lookup.json
```

The model name in that command was the loopback shim's alias, not an Ollama registry tag. Each case retained the deterministic exit status of 2 and wrote a separate draft marked unverified. Elapsed times include the CLI, local inference and file writes from one run; they are not performance guarantees.

| Synthetic fixture | Expected stdout | Draft returned | Compile result | Elapsed |
| --- | ---: | --- | --- | ---: |
| Dictionary stock lookup | `20` | Yes | Incorrectly chained `HashMap::insert` and omitted the required format string in `println!` | 3.75 s |
| Sum of even squares | `56` | Yes | Omitted the required format string in `println!` | 4.05 s |
| Decimal temperature | `72.5` | Yes | Unclosed expression and function delimiters | 2.22 s |

**Outcome: 3/3 drafts returned; 0/3 compiled; 0/3 verified for behavior.** A complete JSON response did not imply complete Rust. Keep draft mode opt-in and review compiler diagnostics before any trusted test. For a follow-up, run the same cases and a larger held-out corpus on native Ollama with a stronger locally installed model, scoring structured response, compile success, and behavior separately.
