"""Verify a local OCI cache against the pinned benchmark, then stream it to Docker."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tarfile

from . import adapter, pilot


def verify(layout, images):
    """Rebuild archive metadata from trusted digests. Ignore unrelated cache files."""
    blobs, layers, index, legacy = {}, set(), [], []

    def check(digest, size=None):
        if not re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
            raise ValueError(f"Invalid digest {digest}")
        name = "blobs/sha256/" + digest[7:]
        path = layout / name
        if path.is_symlink() or not path.is_file() or (size is not None and path.stat().st_size != size):
            raise ValueError(f"Missing or incorrect blob {digest}")
        if name not in blobs:
            sha = hashlib.sha256()
            with path.open("rb") as source:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    sha.update(chunk)
            if sha.hexdigest() != digest[7:]:
                raise ValueError(f"Incorrect SHA-256 for {digest}")
            blobs[name] = path
        return name

    for tag, digest in images.items():
        path = blobs[check(digest)]
        doc = json.loads(path.read_bytes())
        cfg = doc["config"]
        config = check(cfg["digest"], cfg["size"])
        platform = json.loads(blobs[config].read_bytes())
        if (platform["os"], platform["architecture"]) != ("linux", "amd64"):
            raise ValueError(f"Unexpected platform for {tag}")
        names = [check(row["digest"], row["size"]) for row in doc["layers"]]
        layers.update(names)
        legacy.append({"RepoTags": [tag], "Config": config, "Layers": names})
        index.append({"digest": digest, "size": path.stat().st_size, "mediaType": doc["mediaType"],
                      "annotations": {"org.opencontainers.image.ref.name": tag,
                                      "io.containerd.image.name": "docker.io/" + tag}})
    metadata = {"oci-layout": {"imageLayoutVersion": "1.0.0"},
                "index.json": {"schemaVersion": 2, "manifests": index,
                               "mediaType": "application/vnd.oci.image.index.v1+json"},
                "manifest.json": legacy}
    summary = {"images": len(images), "unique_layers": len(layers), "platform": "linux/amd64",
               "compressed_layer_bytes": sum(blobs[name].stat().st_size for name in layers)}
    return metadata, blobs, summary


def write_archive(stream, metadata, blobs):
    with tarfile.open(fileobj=stream, mode="w|", bufsize=1024 * 1024) as tar:
        for name, value in metadata.items():
            content = json.dumps(value).encode()
            info = tarfile.TarInfo(name)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
        for name, path in blobs.items():
            tar.add(path, arcname=name, recursive=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("home", type=Path)
    parser.add_argument("--project", choices=adapter.PROJECTS, default="navidrome")
    parser.add_argument("--verify-only", action="store_true", help="no container service required")
    args = parser.parse_args()
    home = args.home.resolve()
    harness = home / "SWE-Milestone"
    sys.path.insert(0, str(harness))
    ids = pilot.inspect_task(harness, home / "SWE-Milestone-data", args.project)["classifications"]
    if not args.verify_only and pilot.docker_preflight(harness, ids, args.project)["ready"]:
        print("本地已加载全部官方镜像。")
        return
    result = verify(home / "runtime/oci", pilot.required_images(harness, ids, args.project))
    metadata, blobs, summary = result
    print(json.dumps(summary), flush=True)
    if not args.verify_only:
        with subprocess.Popen(["docker", "image", "load"], stdin=subprocess.PIPE) as proc:
            with proc.stdin:
                write_archive(proc.stdin, metadata, blobs)
            if proc.wait():
                raise SystemExit("导入官方镜像失败。未启动做题模型。")


if __name__ == "__main__":
    main()
