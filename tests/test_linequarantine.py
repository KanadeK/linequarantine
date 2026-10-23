import contextlib
import hashlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from linequarantine.cli import main
from linequarantine.core import BundleError, reconstruct, split_file, validate_record, verify_bundle


class RecordTests(unittest.TestCase):
    def test_every_json_value_type_is_allowed(self):
        for record in (
            b"null\n",
            b"true\n",
            b"0\r\n",
            b"[]\n",
            b"{}\n",
            b'"hello"',
            b"1e999999",
            b"9" * 5000,
        ):
            with self.subTest(record=record[:30]):
                self.assertIsNone(validate_record(record))

    def test_strict_rejection_codes(self):
        cases = {
            b"\n": "blank",
            b" \t\r\n": "blank",
            b"\xef\xbb\xbf{}\n": "bom",
            b'"\xff"\n': "invalid_utf8",
            b"not-json\n": "invalid_json",
            b'{"x":1,"x":2}\n': "duplicate_key",
            b'{"a":[{"x":1,"x":2}]}\n': "duplicate_key",
            b"NaN\n": "non_finite_number",
            b"Infinity": "non_finite_number",
            b"-Infinity": "non_finite_number",
            b'"\\ud800"': "surrogate",
            b'{"\\udfff":1}': "surrogate",
        }
        for record, reason in cases.items():
            with self.subTest(reason=reason):
                self.assertEqual(validate_record(record), reason)

    def test_surrogate_pair_is_valid(self):
        self.assertIsNone(validate_record(b'"\\ud83d\\ude00"'))

    def test_nesting_limit_is_an_explicit_rejection(self):
        self.assertEqual(validate_record(b"[" * 2000 + b"0" + b"]" * 2000), "nesting_limit")

    def test_explicit_nesting_boundary_and_quoted_brackets(self):
        self.assertIsNone(validate_record(b"[" * 128 + b"0" + b"]" * 128))
        self.assertEqual(validate_record(b"[" * 129 + b"0" + b"]" * 129), "nesting_limit")
        self.assertIsNone(validate_record(json.dumps("[" * 300 + '\\"').encode()))


class BundleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "source.jsonl"
        self.bundle = self.root / "bundle"

    def split(self, data, **kwargs):
        self.source.write_bytes(data)
        return split_file(self.source, self.bundle, **kwargs)

    def metadata(self):
        return json.loads((self.bundle / "receipt.json").read_text(encoding="utf-8"))

    def write_receipt(self, receipt):
        (self.bundle / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")

    def rewrite_ledger(self, transform):
        records = [
            json.loads(line) for line in (self.bundle / "ledger.jsonl").read_text().splitlines()
        ]
        transform(records)
        data = "".join(json.dumps(record) + "\n" for record in records).encode()
        (self.bundle / "ledger.jsonl").write_bytes(data)
        receipt = self.metadata()
        receipt["artifacts"]["ledger.jsonl"] = {
            "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        self.write_receipt(receipt)

    def test_mixed_binary_round_trip_and_offsets(self):
        data = b'{"a":1}\r\n\xff\nnull\n{"x":1,"x":2}\n"last"'
        receipt = self.split(data)
        self.assertEqual(receipt["counts"], {"accepted": 3, "rejected": 2})
        self.assertEqual((self.bundle / "accepted.jsonl").read_bytes(), b'{"a":1}\r\nnull\n"last"')
        self.assertEqual((self.bundle / "rejected.bin").read_bytes(), b'\xff\n{"x":1,"x":2}\n')
        records = [
            json.loads(line) for line in (self.bundle / "ledger.jsonl").read_text().splitlines()
        ]
        self.assertEqual(records[1]["source_offset"], len(b'{"a":1}\r\n'))
        self.assertEqual(records[2]["stream_offset"], len(b'{"a":1}\r\n'))
        self.assertEqual(
            verify_bundle(self.bundle)["source"]["sha256"], hashlib.sha256(data).hexdigest()
        )
        recovered = self.root / "recovered"
        reconstruct(self.bundle, recovered)
        self.assertEqual(recovered.read_bytes(), data)
        self.assertEqual(self.source.read_bytes(), data)

    def test_no_payload_or_source_path_in_metadata(self):
        secret = b"private-value-canary-314159"
        self.split(b'{"private":"' + secret + b'"}\n{"private":"' + secret + b'","private":0}\n')
        for name in ("receipt.json", "ledger.jsonl"):
            raw = (self.bundle / name).read_bytes()
            self.assertNotIn(secret, raw)
            self.assertNotIn(str(self.source).encode(), raw)

    def test_oversize_line_drains_without_losing_next_record(self):
        giant = b'"' + b"x" * 200000 + b'"\n'
        data = giant + b"null\n"
        receipt = self.split(data, max_line_bytes=8)
        self.assertEqual(receipt["counts"], {"accepted": 1, "rejected": 1})
        self.assertEqual((self.bundle / "rejected.bin").read_bytes(), giant)
        rebuilt = self.root / "rebuilt"
        reconstruct(self.bundle, rebuilt)
        self.assertEqual(rebuilt.read_bytes(), data)

    def test_oversize_final_line_without_lf(self):
        self.split(b"1\n" + b"x" * 10000, max_line_bytes=5)
        self.assertEqual(verify_bundle(self.bundle)["counts"], {"accepted": 1, "rejected": 1})

    def test_exact_limit_includes_lf(self):
        receipt = self.split(b"null\ntrue\nfalse\n", max_line_bytes=5)
        self.assertEqual(receipt["counts"], {"accepted": 2, "rejected": 1})

    def test_empty_file(self):
        receipt = self.split(b"")
        self.assertEqual(receipt["source"]["records"], 0)
        recovered = self.root / "empty"
        reconstruct(self.bundle, recovered)
        self.assertEqual(recovered.read_bytes(), b"")

    def test_all_bad_data_remains_recoverable(self):
        data = b"bad\n\n\xff\n"
        self.split(data)
        recovered = self.root / "bad-recovered"
        reconstruct(self.bundle, recovered)
        self.assertEqual(recovered.read_bytes(), data)

    def test_existing_output_directory_is_preserved(self):
        self.bundle.mkdir()
        sentinel = self.bundle / "keep"
        sentinel.write_bytes(b"user data")
        with self.assertRaises(FileExistsError):
            self.split(b"null\n")
        self.assertEqual(sentinel.read_bytes(), b"user data")

    def test_missing_input_and_nonregular_input_create_nothing(self):
        with self.assertRaises(FileNotFoundError):
            split_file(self.source, self.bundle)
        with self.assertRaises(BundleError):
            split_file(self.root, self.bundle)
        self.assertFalse(self.bundle.exists())

    def test_invalid_limits(self):
        self.source.write_bytes(b"null")
        for limit in (0, -1, 67108865, True):
            with self.assertRaises(BundleError):
                split_file(self.source, self.bundle, max_line_bytes=limit)
        self.assertFalse(self.bundle.exists())

    def test_input_change_rejects_bundle_and_cleans_owned_files(self):
        self.source.write_bytes(b"null\n")
        with (
            patch("linequarantine.core._fingerprint", side_effect=["before", "after"]),
            self.assertRaises(BundleError),
        ):
            split_file(self.source, self.bundle)
        self.assertFalse(self.bundle.exists())

    def test_io_failure_cleans_owned_output(self):
        self.source.write_bytes(b"null\n")
        with (
            patch("linequarantine.core._sync", side_effect=OSError("disk full")),
            self.assertRaises(OSError),
        ):
            split_file(self.source, self.bundle)
        self.assertFalse(self.bundle.exists())

    def test_reconstruct_never_clobbers(self):
        self.split(b"null\n")
        existing = self.root / "existing"
        existing.write_bytes(b"important")
        with self.assertRaises(FileExistsError):
            reconstruct(self.bundle, existing)
        self.assertEqual(existing.read_bytes(), b"important")

    def test_data_tampering_fails_before_output_creation(self):
        self.split(b"null\nbad\n")
        for name in ("accepted.jsonl", "rejected.bin", "ledger.jsonl"):
            path = self.bundle / name
            original = path.read_bytes()
            path.write_bytes(original + b"x")
            with self.assertRaises(BundleError):
                reconstruct(self.bundle, self.root / "recovered")
            self.assertFalse((self.root / "recovered").exists())
            path.write_bytes(original)

    def test_ledger_offset_tampering_even_with_updated_receipt(self):
        self.split(b"null\nbad\n")
        self.rewrite_ledger(lambda records: records[0].update(source_offset=1))
        recovered = self.root / "recovered"
        with self.assertRaises(BundleError):
            reconstruct(self.bundle, recovered)
        self.assertFalse(recovered.exists())

    def test_per_record_hash_tampering(self):
        self.split(b"null\n")
        self.rewrite_ledger(lambda records: records[0].update(sha256="0" * 64))
        with self.assertRaises(BundleError):
            verify_bundle(self.bundle)

    def test_ledger_record_validation(self):
        self.split(b"null\nbad\n")
        original_ledger = (self.bundle / "ledger.jsonl").read_bytes()
        original_receipt = (self.bundle / "receipt.json").read_bytes()
        mutations = (
            {"line": True},
            {"length": 0},
            {"stream": []},
            {"stream": "other"},
            {"sha256": "bad"},
            {"code": "unexpected"},
            {"extra": 1},
        )
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                (self.bundle / "ledger.jsonl").write_bytes(original_ledger)
                (self.bundle / "receipt.json").write_bytes(original_receipt)
                self.rewrite_ledger(lambda records, mutation=mutation: records[0].update(mutation))
                with self.assertRaises(BundleError):
                    verify_bundle(self.bundle)

    def test_truncated_or_unaccounted_ledger(self):
        self.split(b"null\ntrue\n")
        self.rewrite_ledger(lambda records: records.pop())
        with self.assertRaises(BundleError):
            verify_bundle(self.bundle)

    def test_ledger_cannot_read_past_artifact(self):
        self.split(b"null\n")
        self.rewrite_ledger(lambda records: records[0].update(length=1000000))
        with self.assertRaises(BundleError):
            verify_bundle(self.bundle)

    def test_receipt_schema_and_count_mismatch(self):
        self.split(b"null\n")
        original = self.metadata()
        mutations = [
            {**original, "schema_version": 99},
            {**original, "schema_version": True},
            {**original, "source": {}},
            {**original, "counts": {"accepted": 2, "rejected": 0}},
            {**original, "artifacts": {"../../outside": {}}},
            {**original, "policy": {"strict_json": False, "max_line_bytes": 10}},
        ]
        for receipt in mutations:
            with self.subTest(receipt=receipt):
                self.write_receipt(receipt)
                with self.assertRaises(BundleError):
                    verify_bundle(self.bundle)

    def test_bad_or_oversize_receipt(self):
        self.split(b"null")
        for raw in (b"not-json", b"[]", b'{"schema_version":1,"schema_version":1}', b" " * 65537):
            (self.bundle / "receipt.json").write_bytes(raw)
            with self.assertRaises(BundleError):
                verify_bundle(self.bundle)

    def test_source_digest_mismatch(self):
        self.split(b"null")
        receipt = self.metadata()
        receipt["source"]["sha256"] = "0" * 64
        self.write_receipt(receipt)
        with self.assertRaises(BundleError):
            verify_bundle(self.bundle)

    def test_missing_receipt_is_incomplete(self):
        self.split(b"null")
        (self.bundle / "receipt.json").unlink()
        with self.assertRaises(FileNotFoundError):
            verify_bundle(self.bundle)

    def test_directory_cannot_masquerade_as_an_artifact(self):
        self.split(b"null")
        path = self.bundle / "accepted.jsonl"
        path.unlink()
        path.mkdir()
        with self.assertRaises(BundleError):
            verify_bundle(self.bundle)

    def test_oversize_ledger_record_is_rejected_after_hash_validation(self):
        self.split(b"null")
        raw = b" " * 5000 + b"\n"
        (self.bundle / "ledger.jsonl").write_bytes(raw)
        receipt = self.metadata()
        receipt["artifacts"]["ledger.jsonl"] = {
            "bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
        }
        self.write_receipt(receipt)
        with self.assertRaises(BundleError):
            verify_bundle(self.bundle)

    @unittest.skipIf(os.name == "nt", "Creating symlinks may require Windows privileges")
    def test_bundle_links_are_rejected(self):
        self.split(b"null")
        path = self.bundle / "accepted.jsonl"
        path.unlink()
        path.symlink_to(self.source)
        with self.assertRaises(BundleError):
            verify_bundle(self.bundle)

    @unittest.skipIf(os.name == "nt", "POSIX permission semantics")
    def test_private_output_modes(self):
        self.split(b"null")
        self.assertEqual(self.bundle.stat().st_mode & 0o777, 0o700)
        output = self.root / "rebuilt"
        reconstruct(self.bundle, output)
        self.assertEqual(output.stat().st_mode & 0o777, 0o600)

    def test_cli_complete_flow_and_exit_codes(self):
        self.source.write_bytes(b"null\nbad\n")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(main(["split", str(self.source), "--output", str(self.bundle)]), 1)
            self.assertEqual(main(["verify", str(self.bundle)]), 0)
            self.assertEqual(
                main(["reconstruct", str(self.bundle), "--output", str(self.root / "rebuilt")]), 0
            )
        self.assertNotIn("bad", output.getvalue())
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(["verify", str(self.root / "absent")]), 2)

    def test_clean_cli_zero_exit(self):
        self.source.write_bytes(b"null\n")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["split", str(self.source), "--output", str(self.bundle)]), 0)


if __name__ == "__main__":
    unittest.main()
