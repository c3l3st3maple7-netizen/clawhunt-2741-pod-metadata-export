# 外部播客平台元数据导出包（S6-POD-033）

会员空间平台的创始人播客栏目：为一个已就绪的节目一键生成 **小宇宙 / 喜马拉雅 / generic**
三个平台的交付 zip（原音频、3000×3000 与 1400×1400 JPG 封面、metadata.json、
按平台表头生成的 metadata.csv、report.txt）。

`POST .../exports` 先做同步校验并写入 `queued` 导出记录、**立即返回 202 + 任务/导出标识**；
zip 由**后台任务**打包并上传到 **S3 兼容对象存储**（端点与密钥只从环境变量读取），完成后
`GET .../exports/{export_id}` 返回状态（`queued` / `processing` / `completed` / `failed`）和
**对象存储签发的 1 小时（3600 秒）预签名下载链接**。导出前检查嘉宾授权与节目状态，导出记录
写入 `distribution_exports`。

代码、测试、样例包与数据结构迁移都在本仓库；示例节目与嘉宾全部虚构。

## 一、验收标准对应

| # | 验收标准原文 | 实现 | 可复核证据 |
|---|---|---|---|
| 1 | 用虚构节目生成的小宇宙、喜马拉雅导出包各一份附在 PR，文件清单与 scope 一致 | `samples/xiaoyuzhou.zip`、`samples/ximalaya.zip` 由 `scripts/make_samples.py` 从虚构节目生成 | 两个包内均为 `audio/ep-201.mp3`、`covers/cover-3000.jpg`、`covers/cover-1400.jpg`、`metadata.json`、`metadata.csv`、`report.txt`；`samples/file-lists.json` 记录文件清单与 sha256；`tests/test_samples.py` 通过接口导出、经预签名 URL 下载并与该 zip **逐字节相同** |
| 2 | 嘉宾授权未覆盖 podcast_platforms 时返回 422 并列出该嘉宾（有测试） | `app/export.py::assert_authorized` → 422 `guest_channel_not_authorized`，`detail.guests` 列出姓名；同步校验失败时不建记录、不排队、不上传 | `tests/test_export.py::test_guest_without_podcast_platforms_gets_422_and_the_guest_name`（断言 `guests == ["陈 未"]`、零记录、桶内 `exports/` 为空）；`tests/test_async.py::test_refused_requests_are_never_queued_or_uploaded` |
| 3 | 超长标题按映射上限截断，并出现在 report.txt 中（单元测试） | `config/podcast_platform_mapping.yaml` 的 `title_max` + `app/mapping.py::truncate_at_sentence`（句末标点优先，找不到才硬切），截断项写入 `report.txt` | `tests/test_mapping.py::test_truncation_cuts_at_the_last_sentence_end_inside_the_limit`；接口级：`tests/test_export.py::test_overlong_title_is_cut_and_listed_in_the_report`（`- title: 39 -> 25 chars (limit 30)`）；样例包 `samples/xiaoyuzhou.zip` 的 `report.txt` 也含该行 |

## 二、运行

要求 **Python 3.11+**、**PostgreSQL 16**（本仓库在 16.4 上验证）、一个 **S3 兼容对象存储**
（本地用 `moto` server，或 MinIO / 云 S3）。依赖全部固定在 `requirements.txt`（含 `boto3`、
`moto[server]` 仅用于测试与本地 S3 服务）。

| 环境变量 | 必填 | 说明 |
|---|---|---|
| `DATABASE_URL` | 是 | `postgresql+psycopg://user:pw@host:port/db`，代码无默认 DSN |
| `S3_ENDPOINT_URL` | 是 | S3 兼容服务端点，例如 `http://127.0.0.1:5055`（moto）或 `http://127.0.0.1:9000`（MinIO） |
| `S3_BUCKET` | 是 | 存放导出 zip 的桶名 |
| `S3_ACCESS_KEY_ID` | 是 | S3 Access Key（只从环境变量读） |
| `S3_SECRET_ACCESS_KEY` | 是 | S3 Secret Key（只从环境变量读，不落日志、不进 URL） |
| `S3_REGION` | 是 | 签名区域，例如 `us-east-1` |
| `PODCAST_MAPPING_CONFIG` | 否 | 覆盖 `config/podcast_platform_mapping.yaml` 的路径 |

```bash
python -m pip install -r requirements.txt

# 本地 S3 兼容服务（moto）：一个终端里常驻
python -m moto.server -H 127.0.0.1 -p 5055

export DATABASE_URL='postgresql+psycopg://postgres:<口令>@127.0.0.1:5432/qa_2741'
export S3_ENDPOINT_URL='http://127.0.0.1:5055'
export S3_BUCKET='podcast-exports'
export S3_ACCESS_KEY_ID='local-access-key'
export S3_SECRET_ACCESS_KEY='local-secret-key'
export S3_REGION='us-east-1'

python -m alembic upgrade head          # 建表（0001_initial → 0002_export_status）
sh scripts/test.sh                      # PG16 → ruff → mypy → pytest（87 passed）
sh scripts/smoke.sh                     # 真 uvicorn + 真 moto S3 服务：202 → 轮询 → 预签名 URL 下载
python scripts/make_samples.py          # 重新生成 samples/*.zip 与 samples/file-lists.json
```

`scripts/test.sh` 启动本地 PG16（`scripts/pg_start.sh`）、跑 `ruff`/`mypy`/`pytest` 并以 trap
关停；`pytest` 的 `tests/conftest.py` 会自己起一个 `moto` 的 `ThreadedMotoServer`（真实 HTTP）
并通过环境变量指向它，所以测试不需要提前启动 S3 服务。`scripts/smoke.sh` 则自己起
`python -m moto.server` 与 `uvicorn app.asgi:app` 两个真实进程并在结束时一并停止。

MinIO 的端点/密钥用法完全相同（`S3_ENDPOINT_URL=http://127.0.0.1:9000`，先 `mc mb` 建桶或调用
`S3ObjectStorage.ensure_bucket()`）。对象键格式：`exports/{platform}/{episode_id}/{export_id}.zip`。

## 三、接口与后台任务流程

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/admin/podcast/episodes/{id}/exports` | 同步校验通过后写 `queued` 记录并入队后台任务，**202** 立即返回 `export_id`、`task_id`（= export_id）、`status:"queued"`、`status_url`、`Location` 头；**不返回下载链接** |
| GET | `/api/admin/podcast/episodes/{id}/exports/{export_id}` | 查状态：`queued` / `processing` / `completed` / `failed`；`completed` 时带 `download_url`（对象存储签发的 1 小时预签名 URL）、`expires_in:3600`、`file_key`、`files`、`truncated_fields`、`cover_placeholder`；`failed` 时带 `error_code`，`download_url` 为 `null` |
| GET | `/api/admin/podcast/episodes/{id}/exports` | 导出记录（`distribution_exports`），可按 `platform` 过滤、`limit`/`offset` 分页 |
| GET | `/api/admin/podcast/episodes/{id}/export-plan` | 不落盘的 dry run：该期将出现的文件清单 |
| GET | `/healthz` | 存活探针 |

```bash
curl -sS -X POST "$BASE/api/admin/podcast/episodes/$EP/exports" \
  -H 'Content-Type: application/json' -H "X-User-Id: $USER_ID" \
  -d '{"platform":"xiaoyuzhou"}'
# 202 {"export_id":"<uuid>","task_id":"<uuid>","episode_id":"<uuid>","platform":"xiaoyuzhou",
#      "status":"queued","status_url":"/api/admin/podcast/episodes/<ep>/exports/<uuid>"}

curl -sS "$BASE/api/admin/podcast/episodes/$EP/exports/$EXPORT_ID"
# {"id":"<uuid>","platform":"xiaoyuzhou","status":"completed","file_key":"exports/xiaoyuzhou/<ep>/<id>.zip",
#  "error_code":null,"started_at":"...","completed_at":"...",
#  "download_url":"http://127.0.0.1:5055/podcast-exports/exports/...?X-Amz-Algorithm=AWS4-HMAC-SHA256&
#    X-Amz-Credential=...&X-Amz-Date=...&X-Amz-Expires=3600&X-Amz-SignedHeaders=host&X-Amz-Signature=...",
#  "expires_in":3600,"files":[6 项],"truncated_fields":2,"cover_placeholder":false}
```

处理顺序：

1. **请求内同步门禁**（`app/export.py::validate_export_request`）：`platform` 合法 → 节目未软删除
   → 状态属于 `ready / scheduled / published` → 全部嘉宾 `usage_channels` 含 `podcast_platforms`
   → 音频对象在对象存储中存在（`head_object`）。任何一项失败立即返回对应 4xx，**不写记录、
   不入队、不上传任何对象**。
2. 写 `distribution_exports` 记录：`status="queued"`、`file_key=NULL`，提交后返回 **202**。
3. **后台任务**（FastAPI `BackgroundTasks` → `app/export.py::run_export_job`）：`queued`
   → `processing`（记 `started_at`）→ 读音频/封面、按映射生成 zip、`put_object` 上传到桶
   （`ContentType: application/zip`）→ `completed`（写 `file_key`、`truncated_fields`、
   `cover_placeholder`、`completed_at`）。失败时 `status="failed"`、`error_code` 记录原因
   （`storage_error` / `audio_missing` / `packaging_failed` / `export_failed` /
   `episode_not_found`），不上传对象（已上传则尽力删除）。
4. `GET .../exports/{export_id}` 每次对 `completed` 记录重新用对象存储客户端签发 1 小时的
   pre-signed GET URL（boto3 `generate_presigned_url`，AWS SigV4，`ExpiresIn=3600`，path-style）；
   下载由对象存储直接提供，本服务不代理文件、不再做本地 HMAC 签名。

`create_app(storage, task_runner=...)` 允许注入任务执行器：生产用 FastAPI `BackgroundTasks`
（单进程内异步执行，202 发出后才开始打包）；测试用 `RecordingRunner` 把任务挂起以验证
`queued` 态，用 `GatedStorage`/`FailingStorage` 验证 `processing` 与 `failed` 态。
进程重启后遗留的 `queued`/`processing` 记录可由调度器重新投递（`run_export_job(export_id, storage)`
幂等：成功后重跑会覆盖同一 `file_key`）。

错误码（`detail.code`）：`guest_channel_not_authorized`(422，附 `guests` 名单) ·
`episode_not_ready`(409，附 `status`) · `audio_missing`(409，附 `key`) ·
`unknown_platform`(422) · `episode_not_found`(404) · `export_not_found`(404) ·
`invalid_user_id`(400) · `storage_unavailable`(503，同步预检时对象存储不可达，不建记录)。
后台失败码见上。

## 四、zip 内容（固定六项）

```
audio/ep-201.mp3          原音频，逐字节复制（文件名取对象键最后一段，永远落在 audio/ 下）
covers/cover-3000.jpg     3000×3000 JPG（等比中心裁切后缩放，不拉伸变形）
covers/cover-1400.jpg     1400×1400 JPG
metadata.json             platform/title/subtitle/intro/disclosure_text/chapters/guests/tags/
                          season/episode_no/publish_time
metadata.csv              按 YAML 的 csv_headers 生成，utf-8-sig，表头 + 1 行，值内换行压成空格
report.txt                平台、状态、嘉宾、章节数、全部截断项、封面占位说明
```

zip 内条目顺序、时间戳（固定 2026-01-01）与压缩参数固定，因此同一期同一平台的导出是
**可复现的字节流**（`tests/test_samples.py` 用提交的样例包验证）。

## 五、字段映射、纯文本与截断

`config/podcast_platform_mapping.yaml`（可用 `PODCAST_MAPPING_CONFIG` 指向别的文件）：

| 平台 | title | subtitle | intro | disclosure | 标签数 | 标签长 | 嘉宾数 | csv 列 |
|---|---|---|---|---|---|---|---|---|
| xiaoyuzhou | 30 | 20 | 600 | 120 | 3 | 12 | 4 | title, subtitle, intro, … |
| ximalaya | 40 | 25 | 1000 | 160 | 5 | 16 | 6 | album_title, title, summary, … |
| generic | 60 | 40 | 2000 | 200 | 10 | 24 | 10 | title, subtitle, intro, … |

- **默认值是对照当前各平台规则**（标题/介绍长度、标签数量、CSV 列名）**整理的服务端映射**，
  各平台规则随时会变，**上线前必须对照平台最新后台或文档复核一遍**，尤其 ximalaya 的
  `album_title`（本单无专辑实体，暂用节目标题占位）与 CSV 列名。
- 文本字段先转**纯文本**（去掉 HTML 标签、反转义实体、压缩空白、保留句末标点）再计算长度，
  标记不会吃掉平台的字数上限。
- 超长按 `。！？!?；;…` 的最后一个句末标点截断，上限内没有句末标点才硬切；每次截断写一行
  `report.txt`：`title: 39 -> 25 chars (limit 30) "…"`。标签超量、单标签超长、嘉宾超量同样记录。
- 章节文本为 `MM:SS 标题`（`1:05`→`01:05`，`01:00:30`→`60:30`）；缺时间或标题的章节无法定位，
  会被跳过（不做臆造时间）。
- `publish_time` 统一输出 UTC 的 ISO 8601（`2026-06-01T01:00:00+00:00`），不受数据库会话时区影响。

## 六、数据模型与迁移

| 表 | 用途 |
|---|---|
| `pod_export_episode` | 节目（标题、副标题、介绍、合作披露、章节 JSONB、标签 JSONB、季/期号、状态、发布时间、音频键、封面键） |
| `pod_export_guest` | 嘉宾与授权渠道 `usage_channels`（JSONB） |
| `pod_export_episode_guest` | 节目—嘉宾关联与 `position` 排序 |
| `distribution_exports` | 导出记录：`episode_id`、`platform`、`status`、`file_key`（完成前 NULL）、`error_code`、`truncated_fields`、`cover_placeholder`、`started_at`、`completed_at`、`created_by` |

所有业务表统一含 `id(UUID)`、`org_id`、`site_id`、`created_at`、`created_by`、`updated_at`、
`deleted_at`，全部软删除；查询嘉宾时同时按 `deleted_at` 与 `org_id` 过滤，别的组织的嘉宾与
已删除嘉宾不会进入导出包。

```bash
python -m alembic upgrade head     # 0001_initial -> 0002_export_status
python -m alembic downgrade base   # 回滚
```
`migrations/versions/0002_export_status.py` 为后台任务增加 `status`（默认 `queued`，历史
有包的记录回填 `completed`）、`error_code`、`truncated_fields`、`cover_placeholder`、
`started_at`、`completed_at`，并把 `file_key` 改为可空（上传完成后才写入）。
`tests/test_migrations.py` 会把 `alembic upgrade head` 建出的 schema 与 SQLAlchemy 模型逐列
（类型、可空、索引）比对，并验证 downgrade 能干净回滚。

## 七、测试

`sh scripts/test.sh` ＝ PG16 启动 → `ruff` → `mypy` → `pytest`（当前 **87 passed**）。
`pytest` 使用真实 PostgreSQL 16.4（TCP + SCRAM）与真实 S3 兼容 HTTP 服务（`moto` 的
`ThreadedMotoServer`），预签名 URL 通过真实 HTTP GET 下载验证。原始输出见
`docs/test-results.txt`，分层复现见 `docs/reproduce.md`。覆盖：

- **AC 1**：三平台导出各一次，`files` 与 zip 内清单逐项相等；两个提交的样例包经预签名 URL
  下载后逐字节可复现。
- **AC 2**：授权缺 `podcast_platforms` → 422 且 `guests == ["陈 未"]`；且**先查授权再查音频**
  （音频缺失时仍返回 422 而不是 409）；被拒导出零记录、零排队、桶内无上传。
- **AC 3**：句边界截断、硬切回退、limit 0、正好等长；接口级标题截断并出现在 `report.txt`。
- **异步后台任务**（`tests/test_async.py`）：POST 立即 202 `queued` 且桶内无对象、记录无
  `file_key`；任务执行后 `completed` 并返回预签名链接、下载字节 == 桶内对象；阻塞上传时
  `GET` 返回 `processing`、无链接；上传失败 → `failed` + `error_code:"storage_error"` 且无对象；
  入队后音频被删 → `failed` + `audio_missing`；422/409 拒绝不建记录不入队不上传；同步预检时
  对象存储不可达 → 503 `storage_unavailable` 且零记录零上传。
- **S3 兼容存储**（`tests/test_storage.py`）：五个 `S3_*` 环境变量缺一/为空即报错并点名；
  `put`/`get_bytes`/`exists`/`delete` 往返；预签名 URL 为 AWS4-HMAC-SHA256、
  `X-Amz-Expires=3600`、`X-Amz-SignedHeaders=host`、64 位签名，HTTP GET 200 且字节一致，
  URL 中不含 Secret Key；默认 TTL 3600；TTL≤0 报错；对象键 `../`、绝对路径、空段被拒；
  `ensure_bucket` 幂等。
- 状态门：`ready`/`scheduled`/`published` 可导出，`draft` 409，软删除 404。
- 包内容：封面尺寸与 JPEG 格式（另用 `app/images.py` 直接解析 JPEG 头交叉验证）、音频逐字节相同、
  metadata.json 字段集合、CSV 表头/单行/引号转义、章节补零与非法行跳过。
- 记录：`org_id`/`site_id`/`platform`/`file_key`/`status`/`created_by`/时间戳落库；重复导出各自独立。
- 健壮性：损坏封面回退占位并写进 report、嘉宾超平台上限截断、软删除/跨组织嘉宾排除、
  并发 4 路导出互不串号且各自可下载、`X-User-Id` 非法返回 400 而不是 500、对象键越界被拒。
- 迁移：head 与模型一致、downgrade 干净。
- 安全：仓库内无真实邮箱/手机号/身份证/凭据形态字符串；`app/` 除配置的 S3 客户端（boto3）外
  不引入任何出网库，`app/storage.py` 无内置端点/密钥字面量并只读 `S3_*` 环境变量。

### 实跑验证（PG 16.4 + S3 兼容实服务器）

- `docs/test-results.txt`：本轮 `ruff` / `mypy` / `pytest -v`（87 passed）/ `alembic` 与
  `smoke.sh` 的原始输出（绝对路径与本地口令已掩码）。
- `scripts/smoke.sh` 真实启动 `python -m moto.server`（127.0.0.1:5055）与
  `uvicorn app.asgi:app`（127.0.0.1:8089）：
  - `POST 202`（约 37 ms）返回 `status:"queued"`、`export_id == task_id`；
  - `GET` 轮询实测状态迁移 `queued -> processing -> completed`；
  - `download_url` 为 moto 签发的预签名 URL：`X-Amz-Algorithm=AWS4-HMAC-SHA256`、
    `X-Amz-Expires=3600`、`X-Amz-SignedHeaders=host`、64 位 `X-Amz-Signature`；
  - 对预签名 URL 做真实 HTTP GET → `200 application/zip`（3086 字节，zip 六项，
    `testzip()` 为 `None`，音频逐字节等于源对象），并与桶内对象字节完全一致；
  - 未授权节目 `POST` → 422 `guest_channel_not_authorized`，桶内 `exports/` 仍只有完成的 1 个对象；
  - 结束即停掉 uvicorn 与 moto，无残留进程。

## 八、对接点与已知限制

- **对象存储**：`app/storage.py::S3ObjectStorage`（boto3，SigV4，path-style）读
  `S3_ENDPOINT_URL / S3_BUCKET / S3_ACCESS_KEY_ID / S3_SECRET_ACCESS_KEY / S3_REGION`；
  `app.storage.ObjectStore` 是导出器依赖的最小协议（`put` / `get_bytes` / `exists` / `delete` /
  `signed_url`）。桶需要预先存在（本地/测试用 `ensure_bucket()` 创建），生产建议配生命周期规则
  自动清理过期导出对象。预签名 URL 有效期固定 `LINK_TTL_SECONDS = 3600`。
- **后台执行**：当前用 FastAPI `BackgroundTasks` 在服务进程内异步执行（202 响应发出后才开始），
  满足本单「后台任务打包」要求；包体/并发再上一个量级时把 `run_export_job(export_id, storage)`
  作为作业交给外部队列（RQ/Celery/Arq）即可，HTTP 契约不变；建议对长时间停留在
  `queued`/`processing` 的记录加超时重投与清理。
- **管理员鉴权**：由平台网关在 `/api/admin/*` 前完成登录与角色校验并注入 `X-User-Id`，本服务只校验
  其 UUID 形状并记为 `created_by`；接入网关后如需按 `org_id` 限定，可在 `_episode_or_404` 上加条件。
- **嘉宾授权数据**：`pod_export_guest.usage_channels` 由嘉宾授权模块维护，本单只读。
- **封面**：若剪辑侧已提供平台规格封面，替换 `app/export.py::cover_bytes` 即可。
- **映射默认值**：同第五节，上线前需对照各平台最新规则复核（尤其 ximalaya `album_title` 与 CSV 列名）。
- **章节**：缺时间或标题的章节行直接跳过，不臆造时间。

## 九、数据处理与安全

- 仓库内**没有**任何真实个人信息或企业信息：节目、嘉宾、音频、封面全部虚构；
  测试用 `tests/test_privacy.py` 扫描仓库（邮箱/手机号/身份证/凭据形态）与 `app/` 的 import 面。
- 服务只与**配置的对象存储**通信（`S3_ENDPOINT_URL`，boto3）；不引入任何其它出网库、不向
  第三方发送数据，代码中没有内置端点或凭据。
- 密钥只从环境变量读取（`DATABASE_URL`、`S3_ACCESS_KEY_ID`、`S3_SECRET_ACCESS_KEY` 等），
  不落盘、不进日志；Secret Key 不会出现在预签名 URL 中（URL 只含 Access Key ID、范围、过期时间
  与签名）。预签名 URL 由对象存储签发、3600 秒后过期，本服务不代理下载字节。
- 原音频在 zip 里固定落在 `audio/` 下，对象键里的 `../`、绝对路径与空段在 `app/storage.py`
  被拒绝，不会出现路径逃逸。
- 交付物中不出现客户名称；虚拟数据只用于本单。
