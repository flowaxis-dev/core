from hashlib import sha256
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest

from tools.oci import manifest_bytes
from tools.provenance import MATRIX


class OCITests(unittest.TestCase):
    def test_builder_policy(self):
        workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/feature.yml").read_text()
        policy = MATRIX["oci"]
        for marker in ("moby/buildkit@" + policy["buildkit"], "version: " + policy["buildx"],
                       "SOURCE_DATE_EPOCH=" + str(policy["epoch"]), "rewrite-timestamp=true",
                       "--no-cache", 'test "$first" = "$digest"'):
            self.assertIn(marker, workflow)

    def test_image(self):
        files = {}
        def blob(media, raw):
            digest = sha256(raw).hexdigest()
            files["blobs/sha256/" + digest] = raw
            return dict(mediaType="application/vnd.oci.image." + media, size=len(raw), digest="sha256:" + digest)

        layer = blob("layer.v1.tar+gzip", b"test blob")
        cfg = blob("config.v1+json", b'{"os":"linux","architecture":"arm64"}')
        raw = json.dumps(dict(schemaVersion=2, config=cfg, layers=[layer],
                              mediaType="application/vnd.oci.image.manifest.v1+json")).encode()
        desc = blob("manifest.v1+json", raw)
        files["index.json"] = json.dumps(dict(schemaVersion=2, manifests=[desc])).encode()

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "candidate.tar"
            def save():
                with tarfile.open(path, "w") as archive:
                    for name, content in files.items():
                        info = tarfile.TarInfo(name)
                        info.size = len(content)
                        archive.addfile(info, io.BytesIO(content))
            save()
            self.assertEqual(manifest_bytes(path, "arm64"), raw)
            with self.assertRaises(ValueError):
                manifest_bytes(path, "amd64")
            for name in list(files):
                before = files[name]
                files[name] = b"x" * len(before)
                save()
                with self.assertRaises(ValueError):
                    manifest_bytes(path, "arm64")
                files[name] = before
