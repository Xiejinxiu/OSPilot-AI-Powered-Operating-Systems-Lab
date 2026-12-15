# 镜像冻结、SBOM 与漏洞扫描

- `image-lock.json`：外部镜像 digest 与本地 `ospilot-*:dev` 镜像 ID。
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
