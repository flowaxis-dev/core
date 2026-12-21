"""Read a single-platform BuildKit OCI layout without extracting archive paths."""
from hashlib import sha256
import json
import re
import sys
import tarfile


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate metadata")
    return obj


def manifest_bytes(path, arch):
    with tarfile.open(path, "r:") as archive:
        files = {}
        for member in archive:
            if member.isdir():
                continue
            if not member.isfile() or member.name in files:
                raise ValueError("ambiguous archive")
            files[member.name] = member

        def read(name, metadata=True):
            entry = files.get(name)
            if not entry or not entry.size or (metadata and entry.size > 1024 * 1024):
                raise ValueError("missing or oversized OCI entry")
            with archive.extractfile(entry) as stream:
                if metadata:
                    return stream.read()
                return sha256_stream(stream)

        def blob(desc, media, metadata=True):
            digest = desc["digest"]
            if (not re.fullmatch("sha256:[0-9a-f]{64}", digest) or desc["mediaType"] != media
                    or "urls" in desc or "data" in desc):
                raise ValueError("unexpected OCI descriptor")
            name = "blobs/sha256/" + digest[7:]
            data = read(name, metadata)
            actual = sha256(data).hexdigest() if metadata else data
            if actual != digest[7:] or files[name].size != desc["size"]:
                raise ValueError("blob mismatch")
            return data

        index = json.loads(read("index.json"), object_pairs_hook=unique)
        if index.get("schemaVersion") != 2 or len(index["manifests"]) != 1:
            raise ValueError("expected one manifest")
        raw = blob(index["manifests"][0], "application/vnd.oci.image.manifest.v1+json")
        image = json.loads(raw, object_pairs_hook=unique)
        if (image.get("schemaVersion") != 2 or not image.get("layers")
                or image["mediaType"] != "application/vnd.oci.image.manifest.v1+json"):
            raise ValueError("invalid image")
        config = json.loads(blob(image["config"], "application/vnd.oci.image.config.v1+json"),
                            object_pairs_hook=unique)
        if config["os"] != "linux" or config["architecture"] != arch or arch not in ("amd64", "arm64"):
            raise ValueError("unexpected platform")
        for layer in image["layers"]:
            blob(layer, "application/vnd.oci.image.layer.v1.tar+gzip", False)
        return raw


def sha256_stream(stream):
    digest = sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(chunk)
    return digest.hexdigest()


if __name__ == "__main__":
    print(sha256(manifest_bytes(sys.argv[1], sys.argv[2])).hexdigest())
