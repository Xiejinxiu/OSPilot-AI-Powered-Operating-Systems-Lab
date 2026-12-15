# 镜像冻结与 SBOM

- `image-lock.json`：外部镜像 digest 与本地 `ospilot-*:dev` 镜像 ID。
- `sbom/`：15 个镜像的 CycloneDX 1.5 JSON 清单及 `manifest.json`（镜像 ID、SBOM sha256）。
- `generate_image_sbom.py`：使用镜像内 dpkg/apk/Python 包元数据生成清单；`ops/deploy.sh` 构建后自动执行。

```bash
python3 /opt/ospilot/ops/security/generate_image_sbom.py /opt/ospilot/artifacts/sbom
```

局限：Prometheus 系列二进制镜像无包数据库，SBOM 只有容器组件；CVE 漏洞扫描尚未完成（Syft/Grype 下载受网络限制）。不要用本清单替代漏洞扫描结论。
