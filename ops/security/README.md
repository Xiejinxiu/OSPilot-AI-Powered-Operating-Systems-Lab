# 镜像冻结、SBOM 与漏洞扫描

- `image-lock.json`：外部镜像 digest 与本地 `ospilot-*:dev` 镜像 ID。
- Nginx：`ops/images/nginx.Dockerfile` 从冻结的 `nginx:1.27-alpine` 构建 `ospilot-nginx:dev`，构建时通过 Alpine 镜像升级安全包；A/B 已使用该镜像，CVE 从 30 Critical 降到 10。
- `sbom/`：15 个镜像的 CycloneDX 1.5 包清单及 `manifest.json`（镜像 ID、SBOM sha256）。由 `generate_image_sbom.py` 在无 Syft 时生成。
- `sbom-syft.tar.gz`：使用 Syft 1.57.2 生成的 15 个镜像完整 CycloneDX SBOM（解压后为 `sbom-syft/*.cdx.json`）。
- `vuln-scan-summary.json`：Grype 0.122.1 对 Syft SBOM 的扫描汇总；漏洞库 built 2026-12-14。完整 Grype 报告在 A 的 `/opt/ospilot/artifacts/vuln-scan/*.grype.json`。
- `generate_image_sbom.py`：使用镜像内 dpkg/apk/Python 包元数据生成清单；`ops/deploy.sh` 构建后自动执行。

复现：

```bash
# 完整 Syft SBOM
docker run --rm -v /var/run/docker.sock:/var/run/docker.sock anchore/syft:v1.57.2 ospilot-api:dev -o cyclonedx-json > ospilot-api.cdx.json
# Grype 扫描
docker run --rm -v /opt/ospilot/artifacts/sbom-syft:/sbom:ro -v /root/.cache/grype:/.cache/grype \
  -e GRYPE_DB_AUTO_UPDATE=false anchore/grype:v0.122.1 sbom:/sbom/ospilot-api.cdx.json -o json
```

已知限制：Prometheus 系列 Go 二进制镜像在使用 SBOM 扫描时可能因缺少函数符号而按模块粒度匹配，可能产生误报；扫描结果包含未修复 CVE，见 `vuln-scan-summary.json`。

## 工作区硬配额

- A/B 的 `/data/oslab/ws` 是独立 40 GiB loop XFS，挂载参数 `loop,prjquota`（`/etc/fstab` 持久化）；旧工作区已迁移，原 93/94 个目录保留。
- `workspace_quota.sh` 维护 `/etc/ospilot/workspace-projects.tsv`，按 user_id 建 project，每工作区 `bhard=1g`、`ihard=100000`。
- `ospilot-workspace-quota.timer` 每 10 秒重跑；新工作区绑定最多延迟约 10 秒，绑定后为 XFS 硬限制。
- 失败演练：临时 8 MiB/200 inode 限制下 A/B 写入与 inode 创建均受控失败；其他工作区仍可写；测试后恢复 1 GiB/100k。验证摘要见 [验收与运行摘要](../../docs/implementation/验收与运行摘要.md)。
