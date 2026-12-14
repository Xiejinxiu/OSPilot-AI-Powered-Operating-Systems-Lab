#!/usr/bin/env python3
"""检查 20 份报告的存在性、标题、内部链接。只读。"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path("/mnt/d/projects/沙箱实验加智能体")
AUDIT = ROOT / "research/audit"
EXPECTED = [
    "01_项目全景与技术栈.md", "02_项目目录与模块职责.md", "03_功能实现状态清单.md",
    "04_系统总体架构审查.md", "05_核心业务数据流分析.md", "06_数据库设计审查.md",
    "07_OS实验环境审查.md", "08_Sandbox架构与安全审查.md", "09_自动评测系统架构审查.md",
    "10_评测正确性与可信度审查.md", "11_AI_Agent总体架构审查.md", "12_RAG知识库审查.md",
    "13_Agent工具调用与权限审查.md", "14_Agent实际能力测试报告.md", "15_安全审计报告.md",
    "16_性能与稳定性审查.md", "17_工程质量审查.md", "18_问题清单与优先级.md",
    "19_项目整改路线图.md", "20_项目最终审查报告.md",
]

link_re = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
result = {"reports": [], "missing_files": [], "broken_links": [], "todos": []}
for name in EXPECTED:
    path = AUDIT / name
    if not path.exists():
        result["missing_files"].append(name)
        continue
    text = path.read_text(encoding="utf-8")
    first = text.splitlines()[0] if text.splitlines() else ""
    links = 0
    for target in link_re.findall(text):
        target = target.strip()
        if not target or target.startswith(("http://", "https://", "mailto:", "#")):
            continue
        links += 1
        clean = target.split("#", 1)[0]
        if not clean:
            continue
        resolved = (path.parent / clean).resolve()
        if not resolved.exists():
            result["broken_links"].append({"report": name, "target": target})
    for token in ("TODO", "TBD", "待补充", "占位"):
        if token in text:
            result["todos"].append({"report": name, "token": token})
    result["reports"].append({
        "name": name,
        "title": first,
        "lines": len(text.splitlines()),
        "chars": len(text),
        "links": links,
    })

result["count"] = len(result["reports"])
result["all_present"] = len(result["reports"]) == 20
result["broken_count"] = len(result["broken_links"])
print(json.dumps(result, ensure_ascii=False, indent=2))
(AUDIT / "evidence/report_integrity.json").write_text(
    json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
