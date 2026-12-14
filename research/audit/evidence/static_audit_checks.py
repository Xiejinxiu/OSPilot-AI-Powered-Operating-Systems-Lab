#!/usr/bin/env python3
"""静态审查检查（只读、无外网依赖）。运行：
wsl -e python3 /mnt/d/projects/沙箱实验加智能体/research/audit/evidence/static_audit_checks.py
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

ROOT = Path("/mnt/d/projects/沙箱实验加智能体")
OUT = ROOT / "research/audit/evidence/static_audit_checks.json"
OAS30_TYPES = {"apiKey", "http", "oauth2", "openIdConnect"}


def load_yaml(rel):
    return yaml.safe_load((ROOT / rel).read_text(encoding="utf-8"))


def refs(node):
    found = []
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "$ref" and isinstance(v, str):
                found.append(v)
            else:
                found.extend(refs(v))
    elif isinstance(node, list):
        for v in node:
            found.extend(refs(v))
    return found


def resolve(doc, ref):
    if not ref.startswith("#/"):
        return None
    cur = doc
    for part in ref[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def check_openapi():
    results = {}
    for rel in ["artifacts/openapi/agent-service.yaml", "artifacts/openapi/sandbox-agent.yaml"]:
        doc = load_yaml(rel)
        issues = []
        for ref in refs(doc):
            if resolve(doc, ref) is None:
                issues.append("unresolved ref: " + ref)
        schemes = doc.get("components", {}).get("securitySchemes", {})
        for name, scheme in schemes.items():
            if scheme.get("type") not in OAS30_TYPES:
                issues.append("securityScheme %s type %r invalid for OpenAPI 3.0.3" % (name, scheme.get("type")))
        for name in doc.get("security", [{}])[0]:
            if name not in schemes:
                issues.append("undefined security scheme: " + name)
        ops = 0
        for path, item in doc.get("paths", {}).items():
            path_params = set()
            for p in item.get("parameters", []):
                if isinstance(p, dict) and "$ref" in p:
                    target = resolve(doc, p["$ref"]) or {}
                    path_params.add(target.get("name"))
                elif isinstance(p, dict):
                    path_params.add(p.get("name"))
            for method, op in item.items():
                if method not in ("get", "post", "put", "patch", "delete", "head", "options"):
                    continue
                ops += 1
                for p in op.get("parameters", []):
                    if isinstance(p, dict) and "$ref" in p:
                        target = resolve(doc, p["$ref"]) or {}
                        path_params.add(target.get("name"))
                    elif isinstance(p, dict):
                        path_params.add(p.get("name"))
                for token in re.findall(r"\{([^}]+)\}", path):
                    if token not in path_params:
                        issues.append("%s %s missing path parameter: %s" % (method.upper(), path, token))
                if not op.get("responses"):
                    issues.append("%s %s has no responses" % (method.upper(), path))
        results[rel] = {
            "valid_per_basic_checks": not issues,
            "issues": issues,
            "path_count": len(doc.get("paths", {})),
            "operation_count": ops,
            "paths": sorted(doc.get("paths", {})),
            "security_schemes": {n: s.get("type") for n, s in schemes.items()},
            "security": doc.get("security"),
        }
    return results


def check_tools():
    tools = json.loads((ROOT / "artifacts/agent/tools.json").read_text(encoding="utf-8"))
    roles_doc = load_yaml("artifacts/agent/roles.yaml")
    names = [t["function"]["name"] for t in tools]
    strict_violations = {}
    for t in tools:
        fn = t["function"]
        params = fn["parameters"]
        issues = []
        if fn.get("strict") is True:
            if params.get("type") != "object":
                issues.append("root type is not object")
            if params.get("additionalProperties") is not False:
                issues.append("root additionalProperties is not false")
            required = set(params.get("required", []))
            props = set(params.get("properties", {}))
            if required != props:
                issues.append("strict requires all properties required; missing=%s" % sorted(props - required))
        def walk(node, path):
            if isinstance(node, dict):
                if node.get("type") == "object" and node is not params:
                    if node.get("additionalProperties") is not False:
                        issues.append("nested object %s lacks additionalProperties:false" % path)
                for k, v in node.items():
                    walk(v, path + "/" + str(k))
            elif isinstance(node, list):
                for i, v in enumerate(node):
                    walk(v, path + "/%d" % i)
        walk(params, "params")
        if issues:
            strict_violations[fn["name"]] = issues
    role_refs = {r["name"]: r.get("tools", []) for r in roles_doc["roles"]}
    assigned = {n for refs_ in role_refs.values() for n in refs_}
    policy_refs = {}
    for mode, policy in roles_doc.get("tool_policy_defaults", {}).items():
        refs_ = set(policy.get("allow", [])) | set(policy.get("deny", []))
        undefined = sorted(refs_ - set(names))
        if undefined:
            policy_refs[mode] = undefined
    prompt_text = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "artifacts/agent/prompts").glob("*.md"))
    return {
        "tool_count": len(names),
        "strict_violations": strict_violations,
        "role_count": len(role_refs),
        "roles": {r: len(v) for r, v in role_refs.items()},
        "undefined_role_refs": {r: sorted(set(v) - set(names)) for r, v in role_refs.items() if set(v) - set(names)},
        "undefined_policy_refs": policy_refs,
        "tools_not_assigned": sorted(set(names) - assigned),
        "kernel_qemu_tools": sorted(n for n in names if n.startswith("qemu_") or n in ("gdb_control", "trace_syscalls", "code_symbols")),
        "fs_write_defined": "fs_write" in names,
        "grade_layer_enum": ["L0", "L1", "L2", "L3", "L4"],
    }


def check_schema():
    raw = (ROOT / "artifacts/sql/schema.sql").read_text(encoding="utf-8")
    # 去掉 -- 行注释（保留字符串内的 -- 不是本文件的问题）
    sql = "\n".join(line.split("--", 1)[0] for line in raw.splitlines())
    tables = re.findall(r"CREATE TABLE\s+([a-z_]+)\s*\(", sql)
    views = re.findall(r"CREATE VIEW\s+([a-z_]+)", sql)

    def block(name):
        m = re.search(r"CREATE TABLE\s+%s\s*\((.*?)\n\);" % re.escape(name), sql, re.S)
        return m.group(1) if m else ""

    ur = block("user_roles")
    roles = block("roles")
    workspaces = block("workspaces")
    tests = block("test_results")
    audit = block("audit_logs")
    chunks = block("kb_chunks")
    sessions = block("lab_sessions")
    conv = block("agent_conversations")
    checks = {
        "table_count": len(tables),
        "tables": tables,
        "views": views,
        "has_reports_table": any("report" in t for t in tables),
        "has_auth_token_table": any(t in tables for t in ("sessions", "auth_tokens", "login_tokens", "refresh_tokens")),
        "user_roles_pk": (re.search(r"PRIMARY KEY \(([^)]*)\)", ur) or [None, ""])[1],
        "user_roles_course_id_nullable": bool(re.search(r"course_id\s+uuid,", ur)),
        "user_roles_course_fk": "REFERENCES courses" in ur,
        "roles_check": (re.search(r"CHECK \(code IN \(([^)]*)\)\)", roles) or [None, ""])[1],
        "password_hash_nullable": bool(re.search(r"password_hash\s+text,", block("users"))),
        "test_layer_check": (re.search(r"CHECK \(layer IN \(([^)]*)\)\)", tests) or [None, ""])[1],
        "test_results_unique": "UNIQUE" in tests,
        "workspaces_unique_user_lab": bool(re.search(r"UNIQUE\s*\([^)]*lab_version_id[^)]*\)", workspaces)),
        "workspaces_quota": "quota_bytes" in workspaces,
        "qemu_columns": re.findall(r"^\s*(qemu_[a-z_]+)", sql, re.M),
        "kernel_kinds": "kernel_xv6" in sql,
        "object_storage": "MinIO" in sql or "s3_key" in sql,
        "audit_append_only_trigger": bool(re.search(r"(BEFORE|AFTER)\s+(UPDATE|DELETE)", audit)),
        "kb_tsv_config": (re.search(r"to_tsvector\('([a-z]+)'", chunks) or [None, ""])[1],
        "kb_chunk_count_trigger": "chunk_count" in chunks and "trigger" in chunks.lower(),
        "lab_sessions_node_fk": bool(re.search(r"node_id\s+text\s+REFERENCES", sessions)),
        "active_session_where": (re.search(r"uq_active_session_per_lab.*?WHERE status IN \(([^)]*)\)", sql, re.S) or [None, ""])[1],
        "agent_modes": (re.search(r"CHECK \(mode IN \(([^)]*)\)\)", conv) or [None, ""])[1],
        "lab_sessions_status": (re.search(r"CHECK \(status IN \(([^)]*)\)\)", sessions) or [None, ""])[1],
        "transaction_wrapped": sql.lstrip().startswith("BEGIN;") and "COMMIT;" in sql,
    }
    return checks


def check_api_coverage():
    doc = load_yaml("artifacts/openapi/agent-service.yaml")
    paths = sorted(doc["paths"])
    methods = {p: sorted(m for m in item if m in ("get", "post", "put", "patch", "delete")) for p, item in doc["paths"].items()}
    wanted = {
        "login": any("login" in p or p.endswith("/auth") for p in paths),
        "courses": any("/courses" in p for p in paths),
        "enrollments": any("/enrollments" in p for p in paths),
        "teacher_create_lab": any(p.startswith("/api/v1/labs") and "post" in methods.get(p, []) for p in paths),
        "snapshots": any("/snapshots" in p for p in paths),
        "reports": any("/reports" in p or "/report" in p for p in paths),
        "conversation_history": any("/agent/conversations" in p for p in paths),
        "grade_cancel": any("cancel" in p for p in paths),
    }
    return {"paths": paths, "methods": methods, "present": wanted}


def count_code():
    exts = {".py", ".c", ".h", ".sh", ".ts", ".tsx", ".js", ".go", ".rs", ".java", ".sql", ".yaml", ".yml"}
    rows = []
    for p in (ROOT / "artifacts").rglob("*"):
        if p.is_file() and p.suffix in exts:
            rows.append({"file": str(p.relative_to(ROOT)), "lines": len(p.read_text(encoding="utf-8", errors="replace").splitlines())})
    return {
        "files": rows,
        "total_lines": sum(r["lines"] for r in rows),
        "python_loc": sum(r["lines"] for r in rows if r["file"].endswith(".py")),
        "c_loc": sum(r["lines"] for r in rows if r["file"].endswith((".c", ".h"))),
        "shell_loc": sum(r["lines"] for r in rows if r["file"].endswith(".sh")),
        "contract_loc": sum(r["lines"] for r in rows if r["file"].endswith((".yaml", ".yml", ".sql"))),
    }


def main():
    result = {
        "generated_at": "2026-12-14T15:40:00+08:00",
        "openapi": check_openapi(),
        "agent": check_tools(),
        "schema": check_schema(),
        "api_coverage": check_api_coverage(),
        "code_inventory": count_code(),
    }
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
