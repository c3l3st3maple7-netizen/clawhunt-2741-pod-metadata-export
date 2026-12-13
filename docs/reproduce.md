# 复现步骤（离线可跑，不需要模型、不需要外网）

三个层次，从最弱到最强，任何一层失败都不应上线。

## 第 0 层：环境

| 项 | 版本 | 说明 |
|---|---|---|
| Python | 3.11 / 3.12 | 两端都在 CI 跑过 |
| PostgreSQL | 16.4 | 测试启动时断言 `show server_version` 以 `16.` 开头 |
| 依赖 | `requirements.txt` 全量固定版本 | `python -m pip install -r requirements.txt` |

```bash
export DATABASE_URL='postgresql+psycopg://postgres:<口令>@127.0.0.1:55741/qa_2741'
export EXPORT_LINK_SECRET='32 位以上签名密钥'
sh scripts/pg_start.sh     # 已有 PG16 可跳过；没有 root 的环境用这个
python -m alembic upgrade head
```

## 第 1 层：确定性门禁（无模型、无网络）

```bash
python -m ruff check --force-exclude .      # 期望：All checks passed!
python -m mypy app tests migrations         # 期望：Success: no issues found in 20 source files
python -m pytest -q                         # 期望：64 passed
```

`sh scripts/test.sh` 把这三步和 PG 启动/关停串起来（trap 保证关停），是交付时的标准门禁。

## 第 2 层：产物可复现

```bash
python scripts/make_samples.py
git diff --exit-code samples/               # 期望：无差异（zip 内时间戳与顺序固定）
```

`tests/test_samples.py` 会用同一套代码重新导出一遍，并断言与仓库里的
`samples/xiaoyuzhou.zip`、`samples/ximalaya.zip` **逐字节相同**；
`samples/file-lists.json` 里记录了文件清单与 sha256，可单独核对。

## 第 3 层：真实 HTTP 端点（不是进程内 TestClient）

```bash
sh scripts/smoke.sh
```

它会 `alembic upgrade head` → 写入虚构种子数据 → 用 uvicorn 起真实服务 →
HTTP POST 导出 → 用返回的签名链接 HTTP 下载 zip → 校验六个条目 → 再用篡改签名请求确认 403，
最后关掉服务。期望输出（关键行）：

```
POST 202
files ['audio/ep-201.mp3', 'covers/cover-1400.jpg', 'covers/cover-3000.jpg', 'metadata.csv', 'metadata.json', 'report.txt']
truncated_fields 2
DOWNLOAD 200 application/zip <字节数>
TAMPERED 403 bad_signature
zip entries [同上六项]
smoke: OK
```

## 第 4 层：CI

`.github/workflows/ci.yml` 在 GitHub Actions 上用 `postgres:16` 服务容器跑
Python 3.11/3.12 两套：migration upgrade/downgrade → ruff → mypy → pytest → 重新生成 samples
并 `git diff --exit-code`。全部步骤 success 才算通过。

## 常见问题

- **连接被拒**：`scripts/pg_start.sh` 里 `PG_BASE`/`PG_PORT` 与 `DATABASE_URL` 必须指向同一实例；
  同时运行多个任务时各自用不同的 `PG_BASE` 与端口，避免互相 `pg_ctl stop`。
- **`data directory has invalid permissions`**：数据目录必须是 `0700`（脚本会 `chmod`）。
- **`mypy: Library stubs not installed for "yaml"`**：没装 `types-PyYAML`（已在 requirements 固定）。
- **样例包 diff 非空**：说明导出逻辑变了，需要重新生成 samples 并提交（这是有意的）。
