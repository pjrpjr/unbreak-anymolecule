#!/usr/bin/env python3
"""Reproducible probe for US EPA TRI Basic Plus static ZIPs (US_1a/US_1b) and v_tri_form_r_ez."""
import io
import json
import subprocess
import zipfile
from pathlib import Path

SAMPLES_DIR = Path(__file__).resolve().parent.parent / "samples"
SAMPLES_DIR.mkdir(parents=True, exist_ok=True)


def main():
    url = "https://www.epa.gov/system/files/other-files/2025-11/us_2024.zip"
    res = subprocess.run(
        ["curl", "-4", "--http1.1", "-fsSL", "--max-time", "120", url],
        capture_output=True,
        check=True,
    )
    zf = zipfile.ZipFile(io.BytesIO(res.stdout))
    infos = [{"name": i.filename, "size": i.file_size, "compressed": i.compress_size} for i in zf.infolist()]
    meta = {"url": url, "zip_bytes": len(res.stdout), "members": infos, "headers": {}}

    for name in [i.filename for i in zf.infolist()]:
        if any(tag in name.lower() for tag in ["_1a_", "_1b_"]):
            with zf.open(name) as f:
                lines = [f.readline().decode("cp1252", errors="replace").rstrip("\r\n") for _ in range(6)]
            cols = lines[0].split("\t")
            meta["headers"][name] = {
                "delimiter": "TAB",
                "encoding": "cp1252",
                "column_count": len(cols),
                "columns": cols,
                "sample_row_1": lines[1].split("\t")[:45] if len(lines) > 1 else [],
            }
            (SAMPLES_DIR / f"epa_basic_plus_{Path(name).stem}_head5.tsv").write_text("\n".join(lines) + "\n")

    (SAMPLES_DIR / "epa_basic_plus_2024_schema.json").write_text(json.dumps(meta, indent=2))
    print(json.dumps({"zip_bytes": len(res.stdout), "members": len(infos), "extracted": list(meta["headers"].keys())}, indent=2))


if __name__ == "__main__":
    main()
