"""Build a pure-Python wheel of a package whose C extensions are optional (zeroconf).

zeroconf publishes compiled wheels only, which can't install on Android; its source builds
without Cython when SKIP_CYTHON is set. This builds that and tags the wheel py3-none-any.

    python android/tools/pure_wheel.py zeroconf==0.154.1 android/app/wheels
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


def retag(src: Path, out_dir: Path) -> Path:
    with zipfile.ZipFile(src) as z:
        names = z.namelist()
        if any(n.endswith((".so", ".pyd", ".dylib")) for n in names):
            raise SystemExit(f"{src.name} has compiled code; not a pure build")
        files = {n: z.read(n) for n in names}
    dist_info = next(n.split("/")[0] for n in names if n.split("/")[0].endswith(".dist-info"))
    wheel_name = f"{dist_info}/WHEEL"
    text = files[wheel_name].decode()
    text = re.sub(r"^Root-Is-Purelib: .*$", "Root-Is-Purelib: true", text, flags=re.M)
    text = re.sub(r"^Tag: .*\n?", "", text, flags=re.M).rstrip("\n") + "\nTag: py3-none-any\n"
    files[wheel_name] = text.encode()
    record_name = f"{dist_info}/RECORD"
    rows = []
    for n, data in files.items():
        if n == record_name:
            continue
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        rows.append(f"{n},sha256={digest},{len(data)}")
    rows.append(f"{record_name},,")
    files[record_name] = ("\n".join(rows) + "\n").encode()
    name, version = dist_info[: -len(".dist-info")].rsplit("-", 1)
    dest = out_dir / f"{name}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for n, data in files.items():
            info = zipfile.ZipInfo(n, date_time=(2020, 1, 1, 0, 0, 0))  # reproducible
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, data)
    return dest


def main() -> None:
    spec, out = sys.argv[1], Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        env = {**os.environ, "SKIP_CYTHON": "1", "REQUIRE_CYTHON": "0"}
        subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-binary", spec.split("=")[0].split("[")[0],
                        "--no-cache-dir", "--use-pep517", "-w", tmp, spec], check=True, env=env)
        built = next(Path(tmp).glob("*.whl"))
        print("Wrote", retag(built, out))


if __name__ == "__main__":
    main()
