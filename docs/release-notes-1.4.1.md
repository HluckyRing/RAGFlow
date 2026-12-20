# v1.4.1 — v1.4.0 延后项 A 组：502/429 文案修正 + 测试守卫收紧

> 一次**低风险清理版**：不改接口契约、不改默认值、不动状态结构；生产代码只改 `src/server.py`
> 两处错误文案/日志，其余是测试守卫收紧与文档归档。顺带带上 v1.4.0 之后的主线修复
> （`scripts/update_deploy.py` 兼容 Docker 29.7.2）。回退：退到 `v1.4.0`。

## 亮点

### 错误口径更干净

- **502 不再回显上游异常文本**：`POST /api/ask/image/recognize` 读图失败时返回固定文案
  「读图失败，请重试或直接打字提问」；上游异常细节只进日志，并带 `exc_info=True`。
- **429 文案说明两次配额**：图片端点（识别与提交）各扣 1 次限流配额；429 文案改为
  「每 N 秒最多 M 次请求；图片提问的识别与提交各计 1 次」。`/api/chat` 的 429 文案保持原样。

### 测试守卫收紧（防假绿）

- 限流用例改为真跨端点（`/api/chat` ↔ 图片端点）并断言 `1 <= Retry-After <= 60`。
- 新增 `_upload_size` 拿不到大小时、读字节之后第二道大小检查的参数化用例（recognize / submit）。
- 清理 6 个未使用的 `monkeypatch` 形参。
- 前端静态切片守卫 10 处锚点收紧（`function stopStream` → `dropPendingImage` /
  `restorePendingAfterFailure`），堵住 `keeps_the_captured_conversation` 的假绿。
- 新增 `question` 事件就地换 `.msg-image` 的真渲染守卫（Node harness 成功 SSE 流场景）：
  断言 `{stored, mime}` 写回、链接/图片就地换地址、临时 blob 只回收一次、换地址前只允许提交开头那次乐观渲染。

### 部署脚本修复（v1.4.0 之后主线已含）

- `scripts/update_deploy.py` 前置检查 `docker version --format "{{.ServerVersion}}"` 在 Docker 29.7.2
  报模板字段不存在，误报「Docker 守护进程没在跑」→ 改用 `docker info --format "{{.ServerVersion}}"`，
  并补回归测试。

## 验证

- 合并结果 `main@b7f1678`：`python scripts/verify.py` → 退出码 0，三行全 PASS，**1047 passed**
  （环境自检 node v24.18.0 / README 同步 rc=0 / pytest 1047 passed rc=0）。
- 逐提交验证（7/7 全绿）：1041 → 1042 → 1044 → 1046 → 1046 → 1047 → 1047。
- 突变确认：二次大小检查、共享限流器、`Retry-After` 数值、`recognizeImage` cid 锚点、
  `question` 事件四处（`localMsg.image` / revoke / href / 提前 `renderChat`）均改坏即红、改回即绿。
- PR #5 CI：`test` pass 2m36s；main push CI success。

## 接口与变更

| 位置 | 变化 |
| --- | --- |
| `POST /api/ask/image/recognize` 502 | 用户文案固定为「读图失败，请重试或直接打字提问」，不再拼接上游异常 `{e}`；细节进日志（`exc_info=True`） |
| 图片端点 429（`_image_upload_guard`） | 文案补充「图片提问的识别与提交各计 1 次」；状态码、`Retry-After`、限流键逻辑不变 |
| `/api/chat` | 无变化（429 文案、请求/响应契约均不变） |

无新增配置项、无 schema/状态迁移、前端无改动。

## 升级注意

1. `git pull && python scripts/update_deploy.py`（Docker 用户会重建镜像；Docker 29.7.2 用户受益于 preflight 修复）；
2. 前端本版无改动，无需强制刷新；回退：退到 `v1.4.0` 标签/旧镜像即可（数据格式无变化）。

## 已知限制与延后项

- 最终审查 10 条 Minor 均裁定为「可留待后续」，逐条留档在 `docs/session-log/2026-12-20-v140-deferred-a.md` §五。
- B 组：`consumeSSE` 抽取、`committed` 后极短窗口 blob 回收、流中断错误展示。
- C 组：10~15 张真实截图批次；Basic 认证弹窗 / Docker 部署 / 真实 20/60s 配额面手测。
- D 组（非目标）：多图、识别结果持久化、按对话草稿、识别中 AbortController。
- 计划校正（人类裁定，仅归档记录）：任务 5 的 `rendersAtHref` 断言为 `== 1`
  （`submitWithImage` 发请求前已乐观 `renderChat()` 一次），计划草稿误写 `== 0`，不回写计划文件。
