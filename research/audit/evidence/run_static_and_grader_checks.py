#!/usr/bin/env python3
"""只读审查检查：不修改业务代码，不访问外部服务。"""
from __future__ import annotations

import ast
import importlib.util
import json
import os
from pathlib import Path
import shutil
import tempfile
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).with_name("static_and_grader_checks.json")


def load_grader():
    path = ROOT / "artifacts/csapp/grader/grade.py"
    spec = importlib.util.spec_from_file_location("oslab_grade", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def check_answer_inputs():
    grade = load_grader()
    reference = "1:oslab_kernel\n2:4,50,3,67,8,69\n3:0xC0FFEE\n"
    cases = {
        "reference": reference,
        "utf8_bom": reference,
        "crlf": reference.replace("\n", "\r\n"),
        "empty": "",
        "missing_phase3": "1:oslab_kernel\n2:4,50,3,67,8,69\n",
        "missing_colon": "1 oslab_kernel\n2:4,50,3,67,8,69\n3:0xC0FFEE\n",
        "phase2_non_numeric": "1:oslab_kernel\n2:a,b,c,d,e,f\n3:0xC0FFEE\n",
        "phase3_blank": "1:oslab_kernel\n2:4,50,3,67,8,69\n3:\n",
        "duplicate_phase": reference + "1:wrong\n",
    }
    results = []
    with tempfile.TemporaryDirectory(prefix="oslab-audit-") as tmp:
        for name, content in cases.items():
            path = Path(tmp) / f"{name}.txt"
            path.write_text(content, encoding="utf-8-sig" if name == "utf8_bom" else "utf-8")
            ok, message, detail = grade.check_answers(str(path))
            results.append({
                "case": name,
                "l0_pass": ok,
                "message": message,
                "detail": detail,
            })
    return results


def check_openapi(yaml):
    reports = {}
    for relative in ["artifacts/openapi/agent-service.yaml", "artifacts/openapi/sandbox-agent.yaml"]:
        path = ROOT / relative
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
        refs = []

        def walk(value):
            if isinstance(value, dict):
                for key, child in value.items():
                    if key == "$ref" and isinstance(child, str):
                        refs.append(child)
                    else:
                        walk(child)
            elif isinstance(value, list):
                for child in value:
                    walk(child)

        walk(document)
        missing = []
        for ref in refs:
            if not ref.startswith("#/"):
                missing.append({"ref": ref, "reason": "external ref not checked"})
                continue
            current = document
            for part in ref[2:].split("/"):
                part = part.replace("~1", "/").replace("~0", "~")
                if not isinstance(current, dict) or part not in current:
                    missing.append({"ref": ref, "reason": "target missing"})
                    break
                current = current[part]
        reports[relative] = {
            "openapi": document.get("openapi"),
            "path_count": len(document.get("paths", {})),
            "local_ref_count": len(refs),
            "missing_refs": missing,
        }
    return reports


def check_agent(yaml):
    tools_path = ROOT / "artifacts/agent/tools.json"
    roles_path = ROOT / "artifacts/agent/roles.yaml"
    tool_defs = json.loads(tools_path.read_text(encoding="utf-8"))
    names = [item["function"]["name"] for item in tool_defs]
    roles_doc = yaml.safe_load(roles_path.read_text(encoding="utf-8"))
    role_refs = {role["name"]: role.get("tools", []) for role in roles_doc["roles"]}
    undefined_role_refs = {
        role: sorted(set(refs) - set(names))
        for role, refs in role_refs.items()
        if set(refs) - set(names)
    }
    assigned = {name for refs in role_refs.values() for name in refs}
    policy_refs = {}
    for mode, policy in roles_doc.get("tool_policy_defaults", {}).items():
        refs = set(policy.get("allow", [])) | set(policy.get("deny", []))
        undefined = sorted(refs - set(names))
        if undefined:
            policy_refs[mode] = undefined
    return {
        "tool_count": len(names),
        "duplicate_tool_names": sorted({name for name in names if names.count(name) > 1}),
        "role_count": len(role_refs),
        "undefined_role_tool_refs": undefined_role_refs,
        "undefined_policy_tool_refs": policy_refs,
        "tools_not_assigned_to_any_role": sorted(set(names) - assigned),
        "denied_forever_present_in_tools": sorted(set(roles_doc.get("denied_forever", [])) & set(names)),
        "qemu_tools": sorted(name for name in names if name.startswith("qemu_")),
    }


def main():
    python_path = ROOT / "artifacts/csapp/grader/grade.py"
    ast.parse(python_path.read_text(encoding="utf-8"), filename=str(python_path))
    try:
        import yaml
    except ImportError:
        yaml = None

    result = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "root": str(ROOT),
        "environment": {
            "python": shutil.which("python"),
            "docker": shutil.which("docker"),
            "gcc": shutil.which("gcc"),
            "make": shutil.which("make"),
            "psql": shutil.which("psql"),
            "shellcheck": shutil.which("shellcheck"),
        },
        "python_ast": "pass",
        "grader_l0_checks": check_answer_inputs(),
        "openapi": check_openapi(yaml) if yaml else "SKIPPED: PyYAML unavailable",
        "agent": check_agent(yaml) if yaml else "SKIPPED: PyYAML unavailable",
        "static_observations": {
            "grader_tempdir_prefix": "grade-",
            "documented_grader_tmpfs": "/tmp:rw,noexec,size=256m",
            "noexec_runtime_test": "NOT_RUN_BY_THIS_SCRIPT; see runtime_checks.txt for WSL tmpfs reproduction; Docker not tested",
            "bom_full_grade_test": "NOT_RUN_BY_THIS_SCRIPT; see edge_cases.txt for WSL full-grade cases; Docker not tested",
            "postgres_schema_test": "NOT_RUN: PostgreSQL unavailable",
        },
    }
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
