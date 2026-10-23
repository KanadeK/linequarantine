"""Strict JSONL segregation and verified, byte-exact reconstruction."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from contextlib import ExitStack
from pathlib import Path

CHUNK = 64 * 1024
DEFAULT_MAX_LINE = 1024 * 1024
MAX_LINE_LIMIT = 64 * 1024 * 1024
MAX_NESTING = 128
ARTIFACTS = ("accepted.jsonl", "rejected.bin", "ledger.jsonl")
REASONS = {
    "oversize",
    "invalid_utf8",
    "bom",
    "blank",
    "invalid_json",
    "duplicate_key",
    "non_finite_number",
    "surrogate",
    "nesting_limit",
}
HASH = re.compile(r"[0-9a-f]{64}\Z")


class BundleError(ValueError):
    """The operation cannot be completed or the bundle is inconsistent."""


class InvalidRecord(ValueError):
    """A reason code that contains no record contents."""


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise InvalidRecord("duplicate_key")
        result[key] = value
    return result


def _constant(_value):
    raise InvalidRecord("non_finite_number")


def validate_record(data: bytes) -> str | None:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return "invalid_utf8"
    if text.startswith("\ufeff"):
        return "bom"
    if not text.strip():
        return "blank"
    depth = 0
    quoted = False
    escaped = False
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in "[{":
            depth += 1
            if depth > MAX_NESTING:
                return "nesting_limit"
        elif char in "]}":
            depth -= 1
    try:
        # Only syntax is needed: avoid numeric conversion overflow or integer digit limits.
        value = json.loads(
            text,
            object_pairs_hook=_pairs,
            parse_constant=_constant,
            parse_int=lambda _n: 0,
            parse_float=lambda _n: 0,
        )
    except InvalidRecord as exc:
        return str(exc)
    except json.JSONDecodeError:
        return "invalid_json"
    except RecursionError:
        return "nesting_limit"
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            if any(0xD800 <= ord(char) <= 0xDFFF for char in item):
                return "surrogate"
        elif isinstance(item, dict):
            pending.extend(item.keys())
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return None


def _sync(file):
    file.flush()
    os.fsync(file.fileno())


def _fingerprint(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def split_file(source: Path, output: Path, *, max_line_bytes: int = DEFAULT_MAX_LINE) -> dict:
    if type(max_line_bytes) is not int or not 1 <= max_line_bytes <= MAX_LINE_LIMIT:
        raise BundleError("max_line_bytes must be between 1 and 67108864")
    created = []
    owns_directory = False
    try:
        if not stat.S_ISREG(source.stat().st_mode):
            raise BundleError("Input must be a stable regular file")
        with ExitStack() as stack:
            incoming = stack.enter_context(source.open("rb"))
            initial = os.fstat(incoming.fileno())
            if not stat.S_ISREG(initial.st_mode):
                raise BundleError("Input must be a stable regular file")
            output.mkdir(
                mode=0o700
            )  # Exclusive directory ownership: never reuse an existing output.
            owns_directory = True
            streams = {}
            for name in ARTIFACTS:
                streams[name] = stack.enter_context((output / name).open("xb"))
                created.append(output / name)
            hashes = {name: hashlib.sha256() for name in ARTIFACTS}
            sizes = {name: 0 for name in ARTIFACTS}
            counts = {"accepted": 0, "rejected": 0}
            source_hash = hashlib.sha256()
            offset = 0
            line_number = 0
            while first := incoming.readline(max_line_bytes + 1):
                reason = "oversize" if len(first) > max_line_bytes else validate_record(first)
                stream = "rejected" if reason else "accepted"
                name = "rejected.bin" if reason else "accepted.jsonl"
                record_hash = hashlib.sha256()
                length = 0
                stream_offset = sizes[name]
                chunk = first
                while chunk:
                    streams[name].write(chunk)
                    hashes[name].update(chunk)
                    record_hash.update(chunk)
                    source_hash.update(chunk)
                    sizes[name] += len(chunk)
                    length += len(chunk)
                    if chunk.endswith(b"\n") or reason != "oversize":
                        break
                    chunk = incoming.readline(CHUNK)
                line_number += 1
                counts[stream] += 1
                entry = {
                    "line": line_number,
                    "source_offset": offset,
                    "length": length,
                    "stream": stream,
                    "stream_offset": stream_offset,
                    "sha256": record_hash.hexdigest(),
                    "code": reason,
                }
                record = (
                    json.dumps(entry, separators=(",", ":"), ensure_ascii=True) + "\n"
                ).encode("ascii")
                streams["ledger.jsonl"].write(record)
                hashes["ledger.jsonl"].update(record)
                sizes["ledger.jsonl"] += len(record)
                offset += length
            if _fingerprint(initial) != _fingerprint(os.fstat(incoming.fileno())):
                raise BundleError(
                    "Input changed while it was being read; no completed bundle was produced"
                )
            for file in streams.values():
                _sync(file)
            receipt = {
                "schema_version": 1,
                "policy": {"max_line_bytes": max_line_bytes, "strict_json": True},
                "source": {
                    "bytes": offset,
                    "records": line_number,
                    "sha256": source_hash.hexdigest(),
                },
                "counts": counts,
                "artifacts": {
                    name: {"bytes": sizes[name], "sha256": hashes[name].hexdigest()}
                    for name in ARTIFACTS
                },
            }
            # Written last: absence of a receipt always means incomplete output.
            with (output / "receipt.json").open("x", encoding="utf-8", newline="\n") as file:
                created.append(output / "receipt.json")
                json.dump(receipt, file, indent=2, ensure_ascii=True)
                file.write("\n")
                _sync(file)
            return receipt
    except BaseException:
        # Remove only files created by this invocation; never recursively delete user data.
        if owns_directory:
            for path in reversed(created):
                path.unlink(missing_ok=True)
            try:
                output.rmdir()
            except OSError:
                pass  # An unexpected extra file is preserved for manual inspection.
        raise


def _regular(path: Path):
    if not stat.S_ISREG(path.lstat().st_mode):
        raise BundleError("Bundle artifacts must be regular files, not links or devices")


def _metadata(data: bytes) -> dict:
    try:
        value = json.loads(data.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_constant)
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise BundleError("Invalid bundle metadata") from exc
    if not isinstance(value, dict):
        raise BundleError("Metadata must be an object")
    return value


def _integer(value, minimum=0):
    if type(value) is not int or value < minimum:
        raise BundleError("Invalid nonnegative integer in bundle metadata")


def _hash_metadata(value):
    if not isinstance(value, dict) or set(value) != {"bytes", "sha256"}:
        raise BundleError("Invalid artifact hash metadata")
    _integer(value["bytes"])
    if not isinstance(value["sha256"], str) or not HASH.fullmatch(value["sha256"]):
        raise BundleError("Invalid SHA-256 in receipt")


def _load_receipt(bundle: Path) -> dict:
    receipt_path = bundle / "receipt.json"
    _regular(receipt_path)
    with receipt_path.open("rb") as file:
        raw = file.read(65537)
    if len(raw) > 65536:
        raise BundleError("Receipt exceeds 64 KiB")
    receipt = _metadata(raw)
    try:
        if type(receipt["schema_version"]) is not int or receipt["schema_version"] != 1:
            raise BundleError("Unsupported receipt schema")
        if set(receipt["artifacts"]) != set(ARTIFACTS):
            raise BundleError("Receipt must describe exactly the three fixed artifacts")
        for value in receipt["artifacts"].values():
            _hash_metadata(value)
        source = receipt["source"]
        _hash_metadata({"bytes": source["bytes"], "sha256": source["sha256"]})
        _integer(source["records"])
        for kind in ("accepted", "rejected"):
            _integer(receipt["counts"][kind])
        if sum(receipt["counts"][kind] for kind in ("accepted", "rejected")) != source["records"]:
            raise BundleError("Receipt counts disagree")
        limit = receipt["policy"]["max_line_bytes"]
        if (
            type(limit) is not int
            or not 1 <= limit <= MAX_LINE_LIMIT
            or receipt["policy"]["strict_json"] is not True
        ):
            raise BundleError("Unsupported validation policy")
    except (KeyError, TypeError, AttributeError) as exc:
        raise BundleError("Incomplete receipt") from exc
    return receipt


def _verify_hashes(bundle: Path, receipt: dict):
    for name in ARTIFACTS:
        path = bundle / name
        _regular(path)
        digest = hashlib.sha256()
        size = 0
        with path.open("rb") as file:
            while chunk := file.read(CHUNK):
                digest.update(chunk)
                size += len(chunk)
        if {"bytes": size, "sha256": digest.hexdigest()} != receipt["artifacts"][name]:
            raise BundleError("Artifact size or SHA-256 does not match receipt")


def _walk(bundle: Path, receipt: dict, output=None) -> dict:
    source_hash = hashlib.sha256()
    source_offset = 0
    counts = {"accepted": 0, "rejected": 0}
    positions = {"accepted": 0, "rejected": 0}
    line_number = 0
    with ExitStack() as stack:
        streams = {
            kind: stack.enter_context((bundle / name).open("rb"))
            for kind, name in (("accepted", "accepted.jsonl"), ("rejected", "rejected.bin"))
        }
        ledger = stack.enter_context((bundle / "ledger.jsonl").open("rb"))
        while raw := ledger.readline(4097):
            if len(raw) > 4096 or not raw.endswith(b"\n"):
                raise BundleError("Invalid or oversize ledger record")
            entry = _metadata(raw)
            if set(entry) != {
                "line",
                "source_offset",
                "length",
                "stream",
                "stream_offset",
                "sha256",
                "code",
            }:
                raise BundleError("Invalid ledger fields")
            for field in ("line", "source_offset", "length", "stream_offset"):
                _integer(entry[field], 1 if field in ("line", "length") else 0)
            kind = entry["stream"]
            if not isinstance(kind, str) or kind not in streams:
                raise BundleError("Invalid ledger stream")
            if not isinstance(entry["sha256"], str) or not HASH.fullmatch(entry["sha256"]):
                raise BundleError("Invalid record SHA-256")
            if (kind == "accepted" and entry["code"] is not None) or (
                kind == "rejected"
                and (not isinstance(entry["code"], str) or entry["code"] not in REASONS)
            ):
                raise BundleError("Invalid classification code")
            if (
                entry["line"] != line_number + 1
                or entry["source_offset"] != source_offset
                or entry["stream_offset"] != positions[kind]
            ):
                raise BundleError("Ledger order or byte offsets disagree")
            remaining = entry["length"]
            digest = hashlib.sha256()
            while remaining:
                chunk = streams[kind].read(min(remaining, CHUNK))
                if not chunk:
                    raise BundleError("Ledger extends past its artifact")
                digest.update(chunk)
                source_hash.update(chunk)
                if output is not None:
                    output.write(chunk)
                remaining -= len(chunk)
            if digest.hexdigest() != entry["sha256"]:
                raise BundleError("Record SHA-256 disagrees with ledger")
            positions[kind] += entry["length"]
            source_offset += entry["length"]
            line_number += 1
            counts[kind] += 1
        if any(file.read(1) for file in streams.values()):
            raise BundleError("Ledger leaves unaccounted bytes")
    actual = {"bytes": source_offset, "records": line_number, "sha256": source_hash.hexdigest()}
    if actual != receipt["source"] or counts != receipt["counts"]:
        raise BundleError("Reconstructed source or counts disagree with receipt")
    return {"verified": True, "source": actual, "counts": counts}


def verify_bundle(bundle: Path) -> dict:
    receipt = _load_receipt(bundle)
    _verify_hashes(bundle, receipt)
    return _walk(bundle, receipt)


def reconstruct(bundle: Path, output: Path) -> dict:
    receipt = _load_receipt(bundle)
    _verify_hashes(bundle, receipt)
    # Exclusive creation prevents replacement of an input artifact or existing user file.
    descriptor = os.open(output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as file:
            summary = _walk(bundle, receipt, output=file)
            _sync(file)
        return summary
    except BaseException:
        output.unlink(missing_ok=True)
        raise
