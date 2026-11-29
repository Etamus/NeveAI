"""Explicit optional research setup. Never called by the Studio installer."""
import argparse
import hashlib
from pathlib import Path


REPO = "onnx-community/wav2vec2-large-xlsr-53-portuguese-ONNX"
REVISION = "6f425223d83cd1ad134c007798c47f2e122744fd"
FILES = {
    "onnx/model_q4.onnx": "deb83887f3ef7af9b9a103ae243fcca3cff6704f10738258128a4db62e780704",
    "vocab.json": "c556e19617e216947d0a0a6f5b029ba4bf2cc54c005854e0960a1bf64bf0320b",
}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("--download", action="store_true", help="Explicitly fetch the pinned Apache-2.0 files")
    args = p.parse_args()
    for name, expected in FILES.items():
        if args.download:
            from huggingface_hub import hf_hub_download
            hf_hub_download(REPO,name,revision=REVISION,local_dir=args.directory)
        path = args.directory/name
        if not path.is_file():
            p.exit(1, f"Missing {path}\n")
        with path.open("rb") as src:
            if hashlib.file_digest(src,"sha256").hexdigest() != expected:
                p.exit(1, f"Checksum mismatch: {name}\n")
    print("Verified pinned Portuguese CTC model and vocabulary.")


if __name__ == "__main__":
    main()
