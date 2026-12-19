# 复现步骤（离线可跑，不需要模型、不需要外网）

四个层次，从最弱到最强，任何一层失败都不应上线。

## 第 0 层：环境

| 项 | 版本 | 说明 |
|---|---|---|
| Python | 3.11 / 3.12 | CI 两个版本都跑 |
| PostgreSQL | 16.4 | 测试启动时断言 `show server_version` 以 `16.` 开头 |
| S3 兼容对象存储 | `moto[server]` 5.2.7（或 MinIO / 云 S3） | 测试与会话内自起真实 HTTP 服务；上传与 1 小时预签名 URL 下载均走真实 HTTP |
| 依赖 | `requirements.txt` 全量固定版本 | `python -m pip install -r requirements.txt` |

```bash
export DATABASE_URL='postgresql+psycopg://postgres:<口令>@127.0.0.1:55741/qa_2741'
# smoke.sh / make_samples.py 需要 S3_*（pytest 的 conftest 会自起 moto 并覆盖这些变量）
export S3_ENDPOINT_URL='http://127.0.0.1:5055'
export S3_BUCKET='podcast-exports'
export S3_ACCESS_KEY_ID='local-access-key'
export S3_SECRET_ACCESS_KEY='local-secret-key'
export S3_REGION='us-east-1'
sh scripts/pg_start.sh     # 已有 PG16 可跳过；没有 root 的环境用这个
python -m alembic upgrade head
```

## 第 1 层：确定性门禁（无模型、无外网）

```bash
python -m ruff check --force-exclude .      # 期望：All checks passed!
python -m mypy app tests migrations         # 期望：Success: no issues found in 22 source files
python -m pytest -q                         # 期望：87 passed
```

`sh scripts/test.sh` 把这三步和 PG 启动/关停串起来（trap 保证关停），是交付时的标准门禁。
`pytest` 的 `tests/conftest.py` 在会话级 fixture 中启动 `moto.server.ThreadedMotoServer`
（127.0.0.1 随机端口），设置 `S3_*` 环境变量，测试内的预签名 URL 用真实 HTTP 客户端
（`httpx.get`）下载。

## 第 2 层：产物可复现

```bash
python -m moto.server -H 127.0.0.1 -p 5055 &     # 需要有 S3 兼容服务
python scripts/make_samples.py
git diff --exit-code samples/                    # 期望：无差异（zip 内时间戳与顺序固定）
```

`tests/test_samples.py` 会用同一套接口导出、经预签名 URL 下载，并断言与仓库里的
`samples/xiaoyuzhou.zip`、`samples/ximalaya.zip` **逐字节相同**；
`samples/file-lists.json` 里记录了文件清单与 sha256，可单独核对。

## 第 3 层：真实 HTTP 端点（不是进程内 TestClient）

```bash
sh scripts/smoke.sh
```

它会 `alembic upgrade head` → 写入虚构种子数据到 PostgreSQL 与 S3 桶 → 起真实
`python -m moto.server`（S3 兼容对象存储）与 `uvicorn app.asgi:app` →
HTTP `POST` 导出（期待 202 `queued` + `task_id`）→ 轮询 `GET .../exports/{export_id}` →
观察到 `completed` 与 1 小时预签名 URL → 用该 URL 做真实 HTTP 下载 zip → 校验六个条目、
音频字节、`report.txt` 截断行与桶内对象字节一致 → 未授权节目 422 → 停掉两个服务。
期望输出（关键行）：

```
POST 202 (<n> ms)
202 body: {"export_id": "...", "task_id": "...", "status": "queued", "status_url": "..."}
observed statuses: queued -> processing -> completed
presign params: {"X-Amz-Algorithm": "AWS4-HMAC-SHA256", "X-Amz-Expires": "3600", ...} X-Amz-Signature=<64 hex>
DOWNLOAD 200 application/zip <字节数> sha256 <...>
zip entries ['audio/ep-201.mp3', 'covers/cover-1400.jpg', 'covers/cover-3000.jpg', 'metadata.csv', 'metadata.json', 'report.txt']
UNAUTHORIZED 422 {"code": "guest_channel_not_authorized", ...}
stored object == downloaded bytes: True
smoke: OK
```

## 第 4 层：CI

`.github/workflows/ci.yml` 在 GitHub Actions 上用 `postgres:16` 服务容器跑
Python 3.11/3.12 两套：migration upgrade/downgrade → ruff → mypy → pytest →
起 `python -m moto.server` 重新生成 samples 并 `git diff --exit-code` → `sh scripts/smoke.sh`。
全部步骤 success 才算通过。

## 常见问题

- **连接被拒**：`scripts/pg_start.sh` 里 `PG_BASE`/`PG_PORT` 与 `DATABASE_URL` 必须指向同一实例；
  同时运行多个任务时各自用不同的 `PG_BASE` 与端口，避免互相 `pg_ctl stop`。
- **`data directory has invalid permissions`**：数据目录必须是 `0700`（脚本会 `chmod`）。
- **`mypy: Library stubs not installed for "yaml"`**：没装 `types-PyYAML`（已在 requirements 固定）。
- **`missing required S3 environment variables`**：`S3_ENDPOINT_URL/S3_BUCKET/S3_ACCESS_KEY_ID/
  S3_SECRET_ACCESS_KEY/S3_REGION` 缺一即启动报错点名（只从环境变量读，没有默认值）。
- **`NoSuchBucket`**：桶需预先存在；本地/测试调用 `S3ObjectStorage.ensure_bucket()` 或
  `mc mb` / `aws s3 mb` 创建。
- **样例包 diff 非空**：说明导出逻辑变了，需要重新生成 samples 并提交（这是有意的）。
