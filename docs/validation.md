# Validation record — 0.1.0

Executed locally on Windows/Python 3.13.16 on 2026-10-23:

- 34 discovered tests: 32 passed and two POSIX-only symlink/permission tests skipped on Windows. These two execute on Linux/macOS CI.
- Statement coverage: 97.09%. Ruff lint and formatting passed.
- Built wheel and source archive; a fresh virtual environment outside the source checkout installed the wheel without an index or dependencies, ran installed help/version and the exact-reconstruction demo, and uninstalled successfully.
- Token/private-key/machine-path pattern checks passed for the publishable sources. Runtime dependency metadata is empty; MIT licensing and absence of bundled third-party code were checked.
- A real scale experiment processed 100,002 records / 27,660,417 input bytes, including one 20,971,523-byte oversize line at a 65,536-byte cap. It accepted 100,001 records, retained the oversize record, verified the bundle and reconstructed the exact source SHA-256. Split time with tracemalloc enabled was 4.817 seconds; peak traced Python allocations were 319,959 bytes. This single local measurement excludes native allocations/RSS and is not a performance guarantee.

Independent review revisited exact byte accounting, no-clobber output, cleanup ownership, fixed artifact names, source-change detection, metadata limits, tampering failures, privacy claims and the original ingestion use case. An early test exposed reliance on runtime JSON recursion limits; a fixed 128-container preflight and boundary tests replaced that assumption. Regular-file checking was moved before opening the input so a FIFO is not opened while waiting for a writer. Diagnostic metadata intentionally excludes record values, but the data streams remain sensitive.

CI runs six OS/Python combinations (Linux/macOS/Windows, Python 3.11/3.13). See the README badge for actual remote status; configuration is not evidence of execution. No schema correctness, encryption, signed authenticity, live-file snapshot, or power-loss durability is claimed.
