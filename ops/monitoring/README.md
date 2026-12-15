# OSPilot 监控与告警

## 组件

- A：Prometheus、Alertmanager、node_exporter、postgres_exporter、blackbox_exporter，`network_mode: host`，均只监听 `127.0.0.1`。
- B：node_exporter，`127.0.0.1:9100`；A 通过 B 私有 Nginx 的 `/node-metrics/`（仅允许 `127.0.0.1`）经 A→B 隧道抓取。
- 告警接收：Alertmanager → `http://127.0.0.1:9095/alert` → `alert_sink.py`，写入 `/var/log/ospilot/alerts.jsonl`；如配置 `ALERT_WEBHOOK_URL`，同时转发到外部接收端。
- 监控端口：Prometheus `127.0.0.1:9090`、Alertmanager `127.0.0.1:9093`、PG exporter `127.0.0.1:9187`、blackbox `127.0.0.1:9115`。

## 安装/更新

在 A 上：

```bash
cd /opt/ospilot
bash ops/monitoring/install.sh
```

脚本会生成（若不存在）`ops/monitoring/.env.monitoring`、创建只读 `ospilot_monitor` 角色并授予 `pg_monitor`、安装并启动 `ospilot-alert-sink.service`、启动 monitoring compose。

B 上更新：

```bash
cd /opt/ospilot/ops/b-node
docker compose --env-file .env.agent -f docker-compose.yml up -d node-exporter nginx
```

A 的 blackbox 通过现有 A→B 隧道访问 B 私有 Nginx 的 `/healthz`；节点指标通过 `/node-metrics/`。

## 告警规则

- 目标不可达（`up == 0`）2 分钟；
- API `/api/v1/healthz` 探测失败 2 分钟；
- B agent `/healthz` 探测失败 2 分钟；
- 节点内存使用率 >85% 持续 10 分钟；
- 根分区可用空间 <10% 持续 10 分钟。

## 值班与接收人

当前技术链路已落盘和可转发；**外部 human receiver 需要运维填写**。将外部 webhook 写入服务器 `/opt/ospilot/ops/monitoring/.env.alert`：

```text
ALERT_WEBHOOK_URL=https://your-receiver.example/...
```

重启 `ospilot-alert-sink.service` 后生效。没有外部接收人时，告警只会记录在 `/var/log/ospilot/alerts.jsonl`，不满足“有人响应”的值班 Gate。值班演练与运行手册见 `docs/ops/教学运行手册.md`。

## 常用检查

```bash
systemctl status ospilot-alert-sink.service
docker ps --filter name=ospilot- --format '{{.Names}} {{.Status}}'
curl -sS http://127.0.0.1:9090/-/ready
curl -sS 'http://127.0.0.1:9090/api/v1/alerts'
curl -sS http://127.0.0.1:9093/-/ready
tail -f /var/log/ospilot/alerts.jsonl
```

Prometheus/Alertmanager 只绑定本机，远程查看请通过 SSH 隧道，不要直接暴露公网。
