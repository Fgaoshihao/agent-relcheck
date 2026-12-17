"""No actual data, Docker, login, or test images needed."""
import hashlib
import io
import json
import tarfile

import pytest

from evaluation.swe_milestone import offline, pilot


def fixture(root):
    cache = root / "runtime/oci"
    blobs = cache / "blobs/sha256"
    blobs.mkdir(parents=True)

    def store(value):
        content = json.dumps(value).encode()
        digest = hashlib.sha256(content).hexdigest()
        (blobs / digest).write_bytes(content)
        return {"digest": "sha256:" + digest, "size": len(content)}

    layer = store("shared")
    config = store({"os": "linux", "architecture": "amd64"})
    doc = store({"config": config, "mediaType": "application/vnd.oci.image.manifest.v1+json",
                 "layers": [layer]})
    return cache, {"first:v1": doc["digest"], "second:v1": doc["digest"]}, config, layer


def test_rebuilds_archive_from_verified_images_only(tmp_path):
    layout, images, config, layer = fixture(tmp_path)
    (layout / "index.json").write_text("do not use")
    (layout / "ignore").write_text("unrelated")
    metadata, blobs, counts = offline.verify(layout, images)
    assert counts["unique_layers"] == 1 and counts["images"] == 2
    assert counts["compressed_layer_bytes"] == layer["size"]
    out = io.BytesIO()
    offline.write_archive(out, metadata, blobs)
    out.seek(0)
    with tarfile.open(fileobj=out) as tar:
        assert len(tar.getnames()) == 6
        assert "ignore" not in tar.getnames()
        assert [item["RepoTags"][0] for item in json.load(tar.extractfile("manifest.json"))] == list(images)
        assert len(json.load(tar.extractfile("index.json"))["manifests"]) == 2
    digest = images["first:v1"]
    assert pilot._matches_cached_config(tmp_path, digest, {"Id": config["digest"]})
    assert not pilot._matches_cached_config(tmp_path, digest, {"Id": layer["digest"]})


def test_rejects_corrupt_layer_even_at_correct_length(tmp_path):
    layout, images, _, layer = fixture(tmp_path)
    (layout / "blobs/sha256" / layer["digest"][7:]).write_bytes(b"x" * layer["size"])
    with pytest.raises(ValueError, match="SHA-256"):
        offline.verify(layout, images)


def test_rejects_malformed_digest(tmp_path):
    with pytest.raises(ValueError, match="Invalid digest"):
        offline.verify(tmp_path, {"tag": "sha256:../x"})
