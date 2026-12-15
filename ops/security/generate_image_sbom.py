#!/usr/bin/env python3
"""Generate a CycloneDX 1.5 package inventory for OSPilot images.

This is a self-contained fallback that uses only Docker and the package
managers already present in each image. It does not need network access.
"""
import hashlib
import json
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

IMAGES = [
    ("postgres", "postgres:16-alpine"),
    ("nginx", "nginx:1.27-alpine"),
    ("ubuntu", "ubuntu:24.04"),
    ("python", "python:3.11-slim"),
    ("node", "node:22-alpine"),
    ("code-server", "codercom/code-server:4.146.0"),
    ("prometheus", "prom/prometheus:v2.54.1"),
    ("alertmanager", "prom/alertmanager:v0.27.0"),
    ("node-exporter", "prom/node-exporter:v1.8.2"),
    ("postgres-exporter", "quay.io/prometheuscommunity/postgres-exporter:v0.15.0"),
    ("blackbox-exporter", "prom/blackbox-exporter:v0.25.0"),
    ("ospilot-api", "ospilot-api:dev"),
    ("ospilot-agent", "ospilot-agent:dev"),
    ("ospilot-toolchain", "ospilot-toolchain:dev"),
    ("ospilot-ide", "ospilot-ide:dev"),
]

INVENTORY = r"""
if command -v dpkg-query >/dev/null 2>&1; then
  dpkg-query -W -f='deb\t${Package}\t${Version}\t${Architecture}\n' 2>/dev/null || true
fi
if [ -f /lib/apk/db/installed ]; then
  awk -F: '$1=="P"{n=$2} $1=="V"{print "apk\t" n "\t" $2}' /lib/apk/db/installed 2>/dev/null || true
fi
for py in python3 python /usr/local/bin/python3 /usr/local/bin/python; do
  if command -v "$py" >/dev/null 2>&1; then
    "$py" -c "import importlib.metadata as m
for d in m.distributions():
    n=(d.metadata.get('Name') or '') if d.metadata else ''
    if n: print('pypi\\t'+n+'\\t'+str(d.version))" 2>/dev/null || true
    break
  fi
done
"""


def run(*args, **kwargs):
    return subprocess.run(args, text=True, capture_output=True, **kwargs)


def image_info(image: str) -> dict:
    proc = run("docker", "image", "inspect", image)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"cannot inspect {image}")
    return json.loads(proc.stdout)[0]


def collect_packages(image: str) -> list[tuple[str, str, str, str]]:
    proc = run(
        "docker", "run", "--rm", "--network", "none", "--entrypoint", "sh",
        image, "-c", INVENTORY, timeout=180,
    )
    if proc.returncode != 0:
        print(f"warning: package inventory failed for {image}: {proc.stderr[:200]}", file=sys.stderr)
        return []
    packages = []
    for line in proc.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) >= 3 and parts[0] in {"deb", "apk", "pypi"}:
            arch = parts[3] if len(parts) > 3 else ""
            packages.append((parts[0], parts[1], parts[2], arch))
    return packages


def component(kind: str, name: str, version: str, arch: str) -> dict:
    encoded = quote(name, safe="")
    if kind == "pypi":
        purl = f"pkg:pypi/{encoded}@{quote(version, safe='')}"
    elif kind == "deb":
        purl = f"pkg:deb/{encoded}@{quote(version, safe='')}" + (f"?arch={quote(arch, safe='')}" if arch else "")
    else:
        purl = f"pkg:apk/{encoded}@{quote(version, safe='')}"
    return {
        "type": "library",
        "bom-ref": f"{purl}",
        "name": name,
        "version": version,
        "purl": purl,
        "properties": [{"name": "ospilot:package-manager", "value": kind}],
    }


def main() -> int:
    out_dir = Path(sys.argv[1] if len(sys.argv) > 1 else "/opt/ospilot/artifacts/sbom")
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = []
    for label, image in IMAGES:
        info = image_info(image)
        image_id = info.get("Id", "")
        packages = collect_packages(image)
        seen = set()
        components = []
        for kind, name, version, arch in packages:
            key = (kind, name, version, arch)
            if key in seen:
                continue
            seen.add(key)
            components.append(component(kind, name, version, arch))
        components.sort(key=lambda c: (c["name"].lower(), c["version"]))
        bom = {
            "bomFormat": "CycloneDX",
            "specVersion": "1.5",
            "serialNumber": f"urn:uuid:{uuid.uuid4()}",
            "version": 1,
            "metadata": {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "tools": [{"vendor": "OSPilot", "name": "image-inventory", "version": "1.0"}],
                "component": {
                    "type": "container",
                    "bom-ref": f"container:{label}",
                    "name": image,
                    "version": image_id,
                    "hashes": [{"alg": "SHA-256", "content": image_id.split(":", 1)[-1]}],
                },
            },
            "components": components,
        }
        path = out_dir / f"{label}.cdx.json"
        path.write_text(json.dumps(bom, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        manifest.append({
            "label": label,
            "image": image,
            "imageId": image_id,
            "packageCount": len(components),
            "sbom": path.name,
            "sbomSha256": digest,
        })
        print(f"{label}: {len(components)} packages -> {path.name}")
    (out_dir / "manifest.json").write_text(
        json.dumps({"generatedAt": datetime.now(timezone.utc).isoformat(), "images": manifest}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
