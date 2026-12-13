# 外部播客平台元数据导出包（S6-POD-033）

会员空间平台的创始人播客栏目：为一个已就绪的节目一键生成 **小宇宙 / 喜马拉雅 / generic**
三个平台的交付 zip（原音频、3000×3000 与 1400×1400 JPG 封面、metadata.json、
按平台表头生成的 metadata.csv、report.txt），返回对象存储中 **1 小时签名下载链接**。
导出前检查嘉宾授权与节目状态，导出记录写入 `distribution_exports`。

代码、测试、样例包与数据结构迁移都在本仓库；示例节目与嘉宾全部虚构。

## 一、验收标准对应

| # | 验收标准原文 | 实现 | 可复核证据 |
|---|---|---|---|
| 1 | 用虚构节目生成的小宇宙、喜马拉雅导出包各一份附在 PR，文件清单与 scope 一致 | `samples/xiaoyuzhou.zip`、`samples/ximalaya.zip` 由 `scripts/make_samples.py` 从虚构节目生成 | 两个包内均为 `audio/ep-201.mp3`、`covers/cover-3000.jpg`、`covers/cover-1400.jpg`、`metadata.json`、`metadata.csv`、`report.txt`；`samples/file-lists.json` 记录文件清单与 sha256；`tests/test_samples.py` 断言重新导出与该 zip **逐字节相同** |
| 2 | 嘉宾授权未覆盖 podcast_platforms 时返回 422 并列出该嘉宾（有测试） | `app/export.py::assert_authorized` → 422 `guest_channel_not_authorized`，`detail.guests` 列出姓名 | `tests/test_export.py::test_guest_without_podcast_platforms_gets_422_and_the_guest_name`（断言 `guests == ["陈 未"]` 且没有写入导出记录） |
| 3 | 超长标题按映射上限截断，并出现在 report.txt 中（单元测试） | `config/podcast_platform_mapping.yaml` 的 `title_max` + `app/mapping.py::truncate_at_sentence`（句末标点优先，找不到才硬切），截断项写入 `report.txt` | `tests/test_mapping.py::test_truncation_cuts_at_the_last_sentence_end_inside_the_limit`；接口级：`tests/test_export.py::test_overlong_title_is_cut_and_listed_in_the_report`（`- title: 39 -> 25 chars (limit 30)`）；样例包 `samples/xiaoyuzhou.zip` 的 `report.txt` 也含该行 |

## 二、运行

要求 **Python 3.11+**、**PostgreSQL 16**（本仓库在 16.4 上验证）。

```bash
python -m pip install -r requirements.txt
export DATABASE_URL='postgresql+psycopg://postgres:<口令>@127.0.0.1:5432/qa_2741'
export EXPORT_LINK_SECRET='32 位以上的签名密钥'        # 只从环境变量读取

python -m alembic upgrade head      # 建表（迁移见 migrations/versions/0001_initial.py）
sh scripts/test.sh                  # PG16 → ruff → mypy → pytest（64 passed）
python scripts/make_samples.py      # 重新生成 samples/*.zip 与 samples/file-lists.json
```

`scripts/pg_start.sh` 用于没有 root、`initdb` 不可用的环境：复制一份干净的 PG16 数据目录、
以 trust 走本地 socket 设置角色口令与数据库，再切到 `scram-sha-256` 供 TCP 连接；
`scripts/pg_stop.sh` 负责关停（测试脚本用 trap 保证不留残余进程）。
数据库 URL 只从 `DATABASE_URL` 读取，代码里没有默认 DSN。

## 三、接口

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/admin/podcast/episodes/{id}/exports` | body `{"platform":"xiaoyuzhou\|ximalaya\|generic"}` → 202，返回 `export_id`、`download_url`（3600 秒）、`files`、`truncated_fields`、`cover_placeholder` |
| GET | `/api/admin/podcast/episodes/{id}/exports` | 导出记录（`distribution_exports`），可按 `platform` 过滤、`limit`/`offset` 分页 |
| GET | `/api/admin/podcast/episodes/{id}/exports/{export_id}` | 单条导出记录，并重新签发 1 小时下载链接 |
| GET | `/api/admin/podcast/episodes/{id}/export-plan` | 不落盘的 dry run：该期将出现的文件清单 |
| GET | `/files/{file_key}?expires=&signature=` | HMAC-SHA256 签名下载；过期 403 `link_expired`，篡改 403 `bad_signature` |
| GET | `/healthz` | 存活探针 |

```bash
curl -sS -X POST "$BASE/api/admin/podcast/episodes/$EP/exports" \
  -H 'Content-Type: application/json' -H "X-User-Id: $USER_ID" \
  -d '{"platform":"xiaoyuzhou"}'
# 202 {"export_id":"...","status":"packed","download_url":"/files/exports/xiaoyuzhou/<ep>/<uuid>.zip?expires=...&signature=...",
#      "expires_in":3600,"files":[6 项],"truncated_fields":2,"cover_placeholder":false}
```

导出流程：`platform` 合法 → 节目未软删除 → 状态属于 `ready / scheduled / published`
→ 全部嘉宾 `usage_channels` 含 `podcast_platforms` → 读取音频与封面
→ 组装 zip → 写对象存储 → 写 `distribution_exports`。**任何一步失败都不会留下打包文件或记录。**

错误码（`detail.code`）：`guest_channel_not_authorized`(422，附 `guests` 名单) ·
`episode_not_ready`(409，附 `status`) · `audio_missing`(409，附 `key`) ·
`unknown_platform`(422) · `episode_not_found`(404) · `export_not_found`(404) ·
`invalid_user_id`(400) · `link_expired` / `bad_signature` / `file_not_found`(403/404)。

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
| `distribution_exports` | 导出记录：`episode_id`、`platform`、`file_key`、`created_by` |

所有业务表统一含 `id(UUID)`、`org_id`、`site_id`、`created_at`、`created_by`、`updated_at`、
`deleted_at`，全部软删除；查询嘉宾时同时按 `deleted_at` 与 `org_id` 过滤，别的组织的嘉宾与
已删除嘉宾不会进入导出包。

```bash
python -m alembic upgrade head     # 建表
python -m alembic downgrade base   # 回滚
```
`tests/test_migrations.py` 会把 `alembic upgrade head` 建出的 schema 与 SQLAlchemy 模型逐列
（类型、可空、索引）比对，并验证 downgrade 能干净回滚。

## 七、测试

`sh scripts/test.sh` ＝ PG16 启动 → `ruff` → `mypy` → `pytest`（当前 **64 passed**）。
原始输出见 `docs/test-results.txt`。覆盖：

- **AC 1**：三平台导出各一次，`files` 与 zip 内清单逐项相等；两个提交的样例包逐字节可复现。
- **AC 2**：授权缺 `podcast_platforms` → 422 且 `guests == ["陈 未"]`；且**先查授权再读音频**
  （音频缺失时仍返回 422 而不是 409）；被拒的导出不写记录。
- **AC 3**：句边界截断、硬切回退、limit 0、正好等长；接口级标题截断并出现在 `report.txt`。
- 状态门：`ready`/`scheduled`/`published` 可导出，`draft` 409，软删除 404。
- 包内容：封面尺寸与 JPEG 格式（另用 `app/images.py` 直接解析 JPEG 头交叉验证）、音频逐字节相同、
  metadata.json 字段集合、CSV 表头/单行/引号转义、章节补零与非法行跳过。
- 链接：1 小时窗口、到期边界、签名与文件键绑定、篡改、文件被删 404、`Cache-Control: no-store`。
- 记录：`org_id`/`site_id`/`platform`/`file_key`/`created_by` 落库；重复导出各自独立。
- 健壮性：损坏封面回退占位并写进 report、嘉宾超平台上限截断、软删除/跨组织嘉宾排除、
  并发 4 路导出互不串号、`X-User-Id` 非法返回 400 而不是 500、对象键越界被拒。
- 迁移：head 与模型一致、downgrade 干净。
- 安全：仓库内无真实邮箱/手机号/身份证/凭据形态字符串，`app/` 不引入任何出网库。

## 八、对接点（真实工单替换面）

- **对象存储**：`app/storage.py::LocalObjectStorage` 的 `put` / `path_for`（以及 `signed_url` /
  `verify`）即 S3/OSS 替换面，`app.storage.ObjectStore` 是导出器依赖的最小协议；`EXPORT_LINK_SECRET`
  来自环境变量，换成正真对象存储时应改为预签名 URL（TTL 同样 3600 秒）。
- **管理员鉴权**：由平台网关在 `/api/admin/*` 前完成登录与角色校验并注入 `X-User-Id`，本服务只校验
  其 UUID 形状并记为 `created_by`；接入网关后如需按 `org_id` 限定，可在 `_episode_or_404` 上加条件。
- **嘉宾授权数据**：`pod_export_guest.usage_channels` 由嘉宾授权模块维护，本单只读。
- **打包方式**：包体很小，当前在请求内同步打包并返回链接（响应已是 202 + 就绪链接）。若后续包体变大，
  把 `build_package` 放到队列里、以 `GET .../exports/{export_id}` 轮询即可，接口形状不用改。
- **封面**：若剪辑侧已提供平台规格封面，替换 `app/export.py::cover_bytes` 即可。

## 九、数据处理与安全

- 仓库内**没有**任何真实个人信息或企业信息：节目、嘉宾、音频、封面全部虚构；
  测试用 `tests/test_privacy.py` 扫描仓库（邮箱/手机号/身份证/凭据形态）与 `app/` 的 import 面。
- 服务**不向任何外部服务发送数据**：`app/` 只用标准库 + FastAPI/SQLAlchemy/Pillow，出网测试断言为 0。
- 密钥只从环境变量读取（`DATABASE_URL`、`EXPORT_LINK_SECRET`、`PODCAST_MAPPING_CONFIG`），
  不落盘、不进日志；下载链接为 HMAC-SHA256 签名，过期即失效，响应带 `no-store`。
- 交付物中不出现客户名称；虚拟数据只用于本单。
