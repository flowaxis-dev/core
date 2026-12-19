import hashlib
from pathlib import Path
import tempfile
import unittest
import zipfile

from tools.validate_zip import validate_zip


class ArtifactTests(unittest.TestCase):
    def test_profile(self):
        header = b"\x7fELF\x02\x01\x01" + bytes(9) + b"\x02\x00\xb7\x00" + bytes(44)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.zip"

            def write(name="bootstrap", mode=0o100755, data=header, extra=False):
                with zipfile.ZipFile(path, "w") as archive:
                    entry = zipfile.ZipInfo(name)
                    entry.create_system = 3
                    entry.external_attr = mode << 16
                    archive.writestr(entry, data)
                    if extra:
                        archive.writestr("other", data)

            write()
            self.assertEqual(validate_zip(path, "arm64"), hashlib.sha256(path.read_bytes()).hexdigest())
            with self.assertRaises(ValueError):
                validate_zip(path, "amd64")
            path.write_bytes(path.read_bytes().replace(header, header[:-1] + b"x"))
            with self.assertRaises(zipfile.BadZipFile):
                validate_zip(path, "arm64")
            for change in (dict(name="../bootstrap"), dict(mode=0o120755), dict(mode=0o100644),
                           dict(data=bytes(64)), dict(extra=True)):
                write(**change)
                with self.assertRaises(ValueError):
                    validate_zip(path, "arm64")
