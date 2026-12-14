#!/usr/bin/env bash
# 判分器边界用例（只读项目，执行在 /tmp 副本）
set -u
SRC="/mnt/d/projects/沙箱实验加智能体/artifacts/csapp"
WORK="/tmp/oslab-audit"
cd "$WORK" || exit 1
OUT="$WORK/edge_cases.txt"
: > "$OUT"

run_case() {
  local name="$1" answers="$2"
  local out="$WORK/edge_${name}.json"
  printf '\n===== CASE %s =====\n' "$name" | tee -a "$OUT"
  if [[ "$answers" == "__MISSING__" ]]; then
    python3 grader/grade.py --lab lab --answers "$WORK/does-not-exist.txt" --out "$out" >"$WORK/edge_stdout_${name}.txt" 2>&1
  else
    python3 grader/grade.py --lab lab --answers "$answers" --out "$out" >"$WORK/edge_stdout_${name}.txt" 2>&1
  fi
  echo "exit=$?" | tee -a "$OUT"
  if [[ -f "$out" ]]; then
    python3 - "$out" <<'PY' | tee -a "$OUT"
import json,sys
d=json.load(open(sys.argv[1]))
print("score=%s by_layer=%s" % (d["score"], d["by_layer"]))
for t in d["tests"]:
    print("  %-14s %-7s %5s %s" % (t["test_id"], t["status"], t["points"], t["message"]))
PY
  else
    echo "NO RESULT JSON; stderr tail:" | tee -a "$OUT"
    tail -6 "$WORK/edge_stdout_${name}.txt" | tee -a "$OUT"
  fi
}

# BOM + 参考解答（模拟 Windows 记事本）
python3 - <<'PY'
src = open('/tmp/oslab-audit/lab/answers.example.txt', 'rb').read()
open('/tmp/oslab-audit/ans_bom.txt','wb').write(b'\xef\xbb\xbf' + src)
PY
run_case bom "$WORK/ans_bom.txt"

# BOM 直接贴在第一条答案前（无注释行）
printf '\xef\xbb\xbf1:oslab_kernel\n2:4,50,3,67,8,69\n3:0xC0FFEE\n' > "$WORK/ans_bom2.txt"
run_case bom_no_comment "$WORK/ans_bom2.txt"

# 冒号后带前导空格
printf '1: oslab_kernel\n2:4,50,3,67,8,69\n3:0xC0FFEE\n' > "$WORK/ans_space.txt"
run_case leading_space "$WORK/ans_space.txt"

# 答案文件不存在
run_case missing_file "__MISSING__"

# 空答案文件
: > "$WORK/ans_empty.txt"
run_case empty "$WORK/ans_empty.txt"

# 构建失败（语法错误题包）
rm -rf lab_broken
cp -a lab lab_broken
printf 'this is not C\n' >> lab_broken/fake_kernel.c

# 实际构建失败需要 --lab lab_broken，单独跑
printf '\n===== CASE build_fail(lab_broken) =====\n' | tee -a "$OUT"
python3 grader/grade.py --lab lab_broken --answers "$WORK/ans_bom.txt" --out "$WORK/edge_build_fail2.json" >"$WORK/edge_stdout_build_fail2.txt" 2>&1
echo "exit=$?" | tee -a "$OUT"
if [[ -f "$WORK/edge_build_fail2.json" ]]; then
  python3 - "$WORK/edge_build_fail2.json" <<'PY' | tee -a "$OUT"
import json,sys
d=json.load(open(sys.argv[1]))
print("score=%s by_layer=%s" % (d["score"], d["by_layer"]))
for t in d["tests"]:
    print("  %-14s %-7s %5s %s" % (t["test_id"], t["status"], t["points"], t["message"]))
PY
else
  tail -4 "$WORK/edge_stdout_build_fail2.txt" | tee -a "$OUT"
fi
