# Script size benchmark: Rust Everything v0.8

**Largest accepted input tested: exactly 262,144 bytes (256 KiB) per file in each of the seven source languages.** All seven fixtures generated Rust that compiled and printed the independently computed sum. Each 262,145-byte input was rejected before any Rust file was written. The cap counts raw UTF-8 file bytes, including whitespace, comments, and any BOM.

These are synthetic standalone scripts with thousands of supported integer assignments and a short final padding comment, not estimates of arbitrary real-world projects or universal line limits. Unsupported syntax, nesting, and type or scope rules can stop a smaller file. The optional model draft path has its own smaller 32 KiB limit and was not used in this benchmark.

## Results

| Source language | Lines at cap | Assignment statements | Median translation (s) | Rust compile (s) | Rust bytes generated |
| --- | ---: | ---: | ---: | ---: | ---: |
| Python | 4,856 | 4,853 | 0.179 | 0.782 | 519,520 |
| JavaScript | 4,767 | 4,764 | 0.174 | 0.221 | 339,185 |
| TypeScript | 4,767 | 4,764 | 0.166 | 0.206 | 339,185 |
| Java | 4,447 | 4,440 | 0.181 | 0.167 | 359,889 |
| C | 4,447 | 4,440 | 0.151 | 0.497 | 475,341 |
| C++ | 4,446 | 4,440 | 0.162 | 0.501 | 475,426 |
| Go | 4,524 | 4,517 | 0.165 | 0.173 | 366,126 |

Environment: Linux x86_64, Python 3.12.16, rustc 1.91.1 (ed61e7d7e 2025-11-07). Each translation time is the median of 3 wall-clock CLI runs, including startup and output writing. Compilation was measured once per fixture, separately. Treat these as measurements on this setup, not speed guarantees or Windows/macOS results. Output was compared against an independently computed arithmetic sum for each fixture; the benchmark did not build or run the source-language versions.

For a separate shape-limit check, a 509-byte Python expression with 250 nested parenthesis pairs failed with `1:206: too many nested parentheses` and produced no Rust. File size is not a guarantee of acceptance.

## Reproduce

With Python 3.11+ and `rustc` on PATH, run from the repository root:

```sh
python benchmarks/size_limit.py --json my-size-results.json
```

The benchmark generates and runs only its own fixtures, not user-supplied code. See the [machine-readable results](../benchmarks/size_limit_v0.8.json).
