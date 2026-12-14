#!/usr/bin/env python3
"""Check relative markdown links in modified design docs."""
import re
from pathlib import Path

ROOT = Path("/mnt/d/projects/沙箱实验加智能体")
files = [ROOT / "README.md"]
files += sorted((ROOT / "docs/project-plan").glob("*.md"))
files += sorted((ROOT / "docs/archive").glob("*.md"))
files += [ROOT / "docs/ops/服务器与环境.md", ROOT / "docs/ops/教学运行手册.md"]
files += sorted((ROOT / "research").rglob("*.md"))
link_re = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
broken = []
count = 0
for path in files:
    text = path.read_text(encoding="utf-8")
    for target in link_re.findall(text):
        target = target.strip()
        if not target or target.startswith(("http://", "https://", "mailto:", "#")):
            continue
        count += 1
        clean = target.split("#", 1)[0]
        if not clean:
            continue
        resolved = (path.parent / clean).resolve()
        if not resolved.exists():
            broken.append({"file": str(path.relative_to(ROOT)), "target": target})
print({"files": len(files), "links": count, "broken": broken})
