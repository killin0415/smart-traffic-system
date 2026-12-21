# /// script
# requires-python = ">=3.12"
# dependencies = ["pypdf>=5"]
# ///
"""Extract the text of a PDF into a UTF-8 text file.

Dependencies are declared inline (PEP 723); run it with uv, which installs
them into an isolated environment:

    uv run AI-tools/read_pdf.py "references/System Report (1).pdf" references/report_text.txt

The output path defaults to the PDF path with a .txt suffix.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from pypdf import PdfReader


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("pdf", type=Path, help="input PDF")
    parser.add_argument("output", type=Path, nargs="?", help="output .txt (default: <pdf>.txt)")
    args = parser.parse_args()

    out = args.output or args.pdf.with_suffix(".txt")
    reader = PdfReader(args.pdf)
    text = "\n".join((page.extract_text() or "") for page in reader.pages)
    out.write_text(text + "\n", encoding="utf-8")
    print(f"wrote {out} ({len(reader.pages)} pages)")


if __name__ == "__main__":
    main()
