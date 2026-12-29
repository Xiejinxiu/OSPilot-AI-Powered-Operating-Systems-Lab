export function runStatusLabel(status: string | null | undefined): string {
  switch (status) {
    case "queued":
      return "排队中";
    case "preparing":
      return "准备中";
    case "running":
      return "判分中";
    case "done":
      return "已完成";
    case "error":
      return "评测失败";
    case "timeout":
      return "评测超时";
    case "cancelled":
      return "已取消";
    case "idle":
      return "空闲";
    case "none":
    case null:
    case undefined:
    case "":
      return "无判分";
    default:
      return status;
  }
}

export function errorKindLabel(kind: string | null | undefined): string {
  if (!kind) return "";
  if (kind.startsWith("toolchain_missing") || kind.startsWith("unsupported_")) {
    return "题目环境配置异常";
  }
  switch (kind) {
    case "snapshot_missing":
      return "提交快照丢失";
    case "snapshot_extract_failed":
      return "提交快照解析失败";
    case "agent_error":
      return "判题服务异常";
    case "run_timeout":
      return "判题超时";
    case "worker_error":
      return "判题服务异常";
    case "node_fenced":
      return "节点维护中，本次评测已取消";
    case "empty_grader_output":
    case "invalid_grader_json":
      return "判题输出异常";
    case "manifest_invalid":
    case "invalid_max_score":
    case "no_validations":
    case "version_points_mismatch":
    case "validation_asset_missing":
    case "format_input_missing":
    case "semantic_input_missing":
    case "invariant_probe_missing":
    case "question_package_missing":
    case "invalid_question_path":
    case "invalid_hidden_overlay":
    case "hidden_overlay_missing":
    case "invalid_build_command":
    case "submission_missing":
      return "题目或环境配置异常";
    default:
      return "评测异常";
  }
}

export function isRunActive(status: string | null | undefined): boolean {
  return status === "queued" || status === "preparing" || status === "running";
}
