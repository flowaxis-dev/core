"""Inspect the single-file Lambda ZIP profiles without extracting or running it."""
import argparse
import ast
import io
import hashlib
from pathlib import Path
import stat
import zipfile

MIB = 1024 * 1024


def validate_zip(path, arch):
    machine = {"amd64": 62, "arm64": 183}[arch]
    with path.open("rb") as source:
        if not 0 < source.seek(0, 2) <= 50 * MIB:
            raise ValueError("invalid archive size")
        with zipfile.ZipFile(source) as archive:
            entry, = archive.infolist()
            mode = entry.external_attr >> 16
            if (entry.orig_filename != "bootstrap" or entry.create_system != 3
                    or not stat.S_ISREG(mode) or not mode & stat.S_IXUSR
                    or not 64 <= entry.file_size <= 250 * MIB
                    or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                    or entry.flag_bits & 1):
                raise ValueError("invalid bootstrap entry")
            with archive.open(entry) as stream:
                header = stream.read(64)
                if (header[:7] != b"\x7fELF\x02\x01\x01" or header[7] not in (0, 3)
                        or int.from_bytes(header[16:18], "little") not in (2, 3)
                        or int.from_bytes(header[18:20], "little") != machine):
                    raise ValueError("unexpected executable format or architecture")
                # Reading to EOF checks CRC without expanding the file on disk.
                size = len(header)
                while chunk := stream.read(MIB):
                    size += len(chunk)
                if size != entry.file_size:
                    raise ValueError("truncated executable")
        source.seek(0)
        return hashlib.file_digest(source, "sha256").hexdigest()


def validate_package(path, config):
    if config["runtime"]["language"] == "go":
        return validate_zip(path, config["build"].get("env", {}).get("GOARCH", "amd64"))
    if config["runtime"]["language"] != "python" or path.stat().st_size > MIB:
        raise ValueError("unsupported package")
    raw = path.read_bytes()
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        entry, = archive.infolist()
        if (entry.orig_filename != "handler.py" or entry.compress_type != zipfile.ZIP_STORED
                or not 0 < entry.file_size <= MIB):
            raise ValueError("unexpected Python entry")
        source = archive.read(entry)
    if not any(isinstance(n, ast.FunctionDef) and n.name == "handle" for n in ast.parse(source).body):
        raise ValueError("missing handler")
    canonical = io.BytesIO()
    with zipfile.ZipFile(canonical, "w") as archive:
        info = zipfile.ZipInfo("handler.py")
        info.create_system = 3
        info.external_attr = 0o100644 << 16
        archive.writestr(info, source)
    if canonical.getvalue() != raw:
        raise ValueError("noncanonical handler ZIP")
    return hashlib.sha256(raw).hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("--arch", choices=["amd64", "arm64"], required=True)
    args = parser.parse_args()
    print(validate_zip(args.archive, args.arch))
