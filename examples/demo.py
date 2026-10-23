"""Exercise segregation, verification and exact recovery on generated synthetic bytes."""

import hashlib
import json
import tempfile
from pathlib import Path

from linequarantine.core import reconstruct, split_file, verify_bundle


def main():
    original = b'{"id":1,"label":"demo"}\r\n{"id":2,"id":3}\nnot-json\nnull\n{"id":4}'
    with tempfile.TemporaryDirectory(prefix="linequarantine-demo-") as temp:
        root = Path(temp)
        source = root / "events.jsonl"
        source.write_bytes(original)
        bundle = root / "bundle"
        receipt = split_file(source, bundle)
        verified = verify_bundle(bundle)
        rebuilt = root / "original.jsonl"
        reconstruct(bundle, rebuilt)
        if receipt["counts"] != {"accepted": 3, "rejected": 2} or rebuilt.read_bytes() != original:
            raise RuntimeError("Lossless round-trip failed")
        if verified["source"]["sha256"] != hashlib.sha256(original).hexdigest():
            raise RuntimeError("Receipt did not account for all original bytes")
        print(json.dumps(verified, indent=2))
        print(
            "Demo passed: rejected bytes retained; original CRLF and final line recovered exactly."
        )


if __name__ == "__main__":
    main()
