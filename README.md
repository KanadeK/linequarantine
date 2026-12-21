# LineQuarantine

[![CI](https://github.com/KanadeK/linequarantine/actions/workflows/ci.yml/badge.svg)](https://github.com/KanadeK/linequarantine/actions/workflows/ci.yml)
[简体中文](README.zh-CN.md) · [MITNC-1.0](LICENSE)

Keep useful JSONL records without silently losing the bad ones. LineQuarantine splits a file into accepted and rejected **original bytes**, records line numbers and byte offsets, and can reconstruct the entire input exactly—even invalid UTF-8, CRLF and a missing final newline.

For data engineers reviewing damaged exports, ingestion failures or event dumps. No network, data rewriting, external service, or runtime dependencies.

## Install and remove

Python 3.11+ is required. From this repository:

```console
python -m venv .venv
# Activate .venv, then:
python -m pip install .
linequarantine --version
```

PowerShell activation: `.venv\Scripts\Activate.ps1`; POSIX shells: `. .venv/bin/activate`. Or download `linequarantine-0.1.0-py3-none-any.whl` from [Releases](https://github.com/KanadeK/linequarantine/releases) and install it with `python -m pip install ./linequarantine-0.1.0-py3-none-any.whl`. Source builds may download setuptools. The project is not claimed to be on PyPI.

Uninstall: `python -m pip uninstall linequarantine`. The tool creates no configuration or cache. Bundles contain your data; inspect and remove them, reconstructed files and unused virtual environments when no longer needed. Nothing is automatically deleted from the source.

## Complete workflow

```console
linequarantine split events.jsonl --output review
linequarantine verify review
linequarantine reconstruct review --output original-recovered.jsonl
```

The output directory and reconstructed file **must not exist**, even if empty. A split containing rejected records exits **1 after successfully writing the bundle**; allow this exit in a pipeline when you intend to review the rejects. Split exits 0 when all records are accepted. Verify/reconstruct exit 0 on success. Every command exits 2 for usage, incomplete/corrupt artifacts, input changes or I/O errors. `python -m linequarantine` is equivalent.

The bundle has four fixed files:

| File | Contents |
|---|---|
| `accepted.jsonl` | Accepted lines, byte-for-byte, in original order |
| `rejected.bin` | Rejected records, byte-for-byte, including malformed binary data |
| `ledger.jsonl` | One metadata object per input line: line, source offset, byte length, accepted/rejected stream, stream offset, per-record SHA-256 and rejection code |
| `receipt.json` | Schema/policy, counts, total source hash/size and hashes/sizes of all three artifacts; written last |

The ledger and receipt omit source paths and record values. Console output contains only counts, byte sizes and hashes. Both data streams still contain original sensitive data. **This tool is not a redactor or encryptor.**

`verify` checks artifact hashes, ledger ordering, contiguous offsets, per-record hashes, counts and full byte accounting against the source digest. `reconstruct` performs the same checks while interleaving the original streams. A failed reconstruction removes only the newly created output file. Keep the receipt with the bundle. Hashes establish internal integrity against a trusted receipt; they do not authenticate an author or prevent someone from replacing all files and hashes together. Verification does not reclassify records or validate your application's schema.

## Strict acceptance policy

[JSON Lines](https://jsonlines.org/) requires UTF-8 and one JSON value per LF-delimited line. Scalars and `null` are accepted. A final LF is optional. This tool additionally rejects duplicate object keys at any depth, non-standard `NaN`/`Infinity` literals, unpaired Unicode surrogates and nesting beyond 128 containers. Numeric grammar is validated without converting magnitudes to machine floats or integers.

| Rejection code | Meaning |
|---|---|
| `oversize` | Entire line, including CR/LF when present, exceeds the configured byte cap |
| `invalid_utf8` / `bom` | Invalid UTF-8 or a BOM at the start of a record |
| `blank` / `invalid_json` | Blank line or invalid JSON syntax |
| `duplicate_key` | Repeated object key, including nested objects |
| `non_finite_number` | Non-standard NaN/Infinity literal |
| `surrogate` | Unpaired surrogate in a decoded key/string |
| `nesting_limit` | More than 128 nested containers, or an earlier runtime decoder depth limit |

```console
linequarantine split events.jsonl --output review --max-line-bytes 2097152
```

The cap defaults to 1 MiB and can be 1 byte–64 MiB. Oversize lines are streamed directly to the rejected file in chunks; the rest of the file is still processed. Memory grows with the configured line cap and parsed record, not total record count. Data artifacts require roughly the input size plus ledger overhead; reconstruction needs another input-sized file. There is no compression or stdin mode in 0.1.0.

Use a **stable regular input file**. Size/identity/mtime are checked during reading, but this is not a snapshot protocol for concurrently modified files. New bundle directories request mode 0700 on POSIX, and reconstructed files request 0600. Windows uses inherited ACLs; review the output location's permissions. Ordinary failures clean up only newly created files. A killed process or power loss may leave an incomplete directory; a missing receipt means it is not a completed bundle. No hostile concurrent filesystem mutation or power-loss durability guarantee is provided. Bundle artifacts must be regular files, not links or devices.

## Run the reproducible demo

```console
python examples/demo.py
```

It generates synthetic input, segregates duplicate-key and syntax failures, verifies the receipt, restores the original bytes and checks equality. No production file or downloaded fixture is used. [CONTRIBUTING.md](CONTRIBUTING.md) lists lint/test/build commands; [design](docs/design.md) covers decisions and acceptance criteria.

## Alternatives

[jsonlines](https://github.com/wbolster/jsonlines) is a capable reader/writer library; [jq](https://github.com/jqlang/jq) transforms JSON; [tranfi](https://github.com/tranfi/tranfi) provides broader ETL/quarantine; [datasieve](https://github.com/vipul21435/datasieve) targets training-data validation and deduplication. LineQuarantine's boundary is an original-byte split with a ledger that proves complete accounting and enables exact reconstruction. It does not repair application sessions, remove bad records from the source, or infer schemas.
