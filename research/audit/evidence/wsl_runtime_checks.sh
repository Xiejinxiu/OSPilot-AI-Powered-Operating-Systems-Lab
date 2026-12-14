#!/usr/bin/env bash
# 审查用运行时验证脚本（只读项目代码，所有执行发生在 /tmp 副本中）
# 运行：wsl -e bash /mnt/d/projects/沙箱实验加智能体/research/audit/evidence/wsl_runtime_checks.sh
set -u

SRC="/mnt/d/projects/沙箱实验加智能体/artifacts/csapp"
WORK="/tmp/oslab-audit"
rm -rf "$WORK"
mkdir -p "$WORK"
cp -a "$SRC/grader" "$WORK/"
cp -a "$SRC/labs/fakekernel" "$WORK/lab"

cd "$WORK" || exit 1
OUT="$WORK/results.txt"
: > "$OUT"

section() { printf '\n===== %s =====\n' "$1" | tee -a "$OUT"; }

run_grade() {
  local name="$1" answers="$2" tmpdir="${3:-}"
  local out="$WORK/result_${name}.json"
  section "CASE $name"
  if [[ -n "$tmpdir" ]]; then
    TMPDIR="$tmpdir" python3 grader/grade.py --lab lab --answers "$answers" --out "$out" >"$WORK/stdout_${name}.txt" 2>&1
  else
    python3 grader/grade.py --lab lab --answers "$answers" --out "$out" >"$WORK/stdout_${name}.txt" 2>&1
  fi
  local code=$?
  echo "exit_code=$code" | tee -a "$OUT"
  if [[ -f "$out" ]]; then
    python3 - "$out" <<'PY' | tee -a "$OUT"
import json,sys
d=json.load(open(sys.argv[1]))
print("score=%s by_layer=%s" % (d["score"], d["by_layer"]))
for t in d["tests"]:
    print("  %-14s %-7s %5s/%-5s %s" % (t["test_id"], t["status"], t["points"], t["max_points"], t["message"]))
    if t["status"] in ("skip","fail") and t.get("detail"):
        print("    detail=%s" % json.dumps(t["detail"], ensure_ascii=False)[:300])
PY
  else
    echo "NO RESULT JSON" | tee -a "$OUT"
    sed -n '1,20p' "$WORK/stdout_${name}.txt" | tee -a "$OUT"
  fi
}

# ---------- 0. 环境 ----------
section "ENV"
{ uname -a; gcc --version | head -1; make --version | head -1; python3 --version; } | tee -a "$OUT"

# ---------- 1. 参考解答 ----------
run_grade reference lab/answers.example.txt

# ---------- 2. phase3 留空 ----------
printf '1:oslab_kernel\n2:4,50,3,67,8,69\n3:\n' > "$WORK/ans_blank3.txt"
run_grade blank3 "$WORK/ans_blank3.txt"

# ---------- 3. phase2 非整数（6 个字母） ----------
printf '1:oslab_kernel\n2:a,b,c,d,e,f\n3:0xC0FFEE\n' > "$WORK/ans_alpha2.txt"
run_grade alpha2 "$WORK/ans_alpha2.txt"

# ---------- 4. 重复 phase1：先错后对 ----------
printf '1:wrong\n1:oslab_kernel\n2:4,50,3,67,8,69\n3:0xC0FFEE\n' > "$WORK/ans_dup1.txt"
run_grade dup1 "$WORK/ans_dup1.txt"

# ---------- 5. 缺少 phase3 ----------
printf '1:oslab_kernel\n2:4,50,3,67,8,69\n' > "$WORK/ans_missing3.txt"
run_grade missing3 "$WORK/ans_missing3.txt"

# ---------- 6. 生产参数 noexec /tmp 模拟 ----------
section "CASE noexec_tmp (mount tmpfs noexec, TMPDIR inside)"
unshare -Urm bash -c '
  set -u
  mkdir -p /tmp/noexec-audit
  mount -t tmpfs -o noexec,nosuid,size=64m tmpfs /tmp/noexec-audit || { echo "MOUNT_FAILED"; exit 3; }
  echo "mount options: $(findmnt -no OPTIONS /tmp/noexec-audit)"
  printf "#!/bin/sh\necho hi\n" > /tmp/noexec-audit/probe.sh
  chmod +x /tmp/noexec-audit/probe.sh
  /tmp/noexec-audit/probe.sh || echo "probe exit=$?"
  cd /tmp/oslab-audit
  TMPDIR=/tmp/noexec-audit python3 grader/grade.py --lab lab --answers lab/answers.example.txt --out /tmp/oslab-audit/result_noexec.json >/tmp/oslab-audit/stdout_noexec.txt 2>&1
  echo "grader exit=$?"
  python3 - /tmp/oslab-audit/result_noexec.json <<"PY"
import json,sys
d=json.load(open(sys.argv[1]))
print("score=%s by_layer=%s" % (d["score"], d["by_layer"]))
for t in d["tests"]:
    print("  %-14s %-7s %5s %s" % (t["test_id"], t["status"], t["points"], t["message"]))
PY
' 2>&1 | tee -a "$OUT"

echo
echo "results written to $OUT"
