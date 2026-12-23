# 2026-12-24 最终回答思考开关 `ANSWER_THINKING_ENABLED`（v1.5.1）

> 承接 v1.5.0 截图识图问答改造：任务 0 发现 `deepseek-v4.1-flash` 默认开思考，
> 任务 2 按人类裁定把 `llm.stream_answer` 与其它辅助调用都固定关思考。
> 后续确认：辅助调用因小 `max_tokens` 必须固定关，但最终回答无硬 cap，是否思考是质量/延迟/成本取舍。
> 因此给 `stream_answer` 增加独立开关，**默认仍关**。
>
> 分支：`feat/answer-thinking-toggle`（从 `main@23c2a53` 切出）→ PR #7 合并（`29e53aa`）→ **v1.5.1 发布（`3d09d44`）**

## 一、改动

- 新增配置 `ANSWER_THINKING_ENABLED`（`.env` / `src/config.py`），默认 `0`（关）：
  - `0`：`llm.stream_answer` 传 `extra_body={"thinking": {"type": "disabled"}}`，与 v1.5.0 逐位一致；
  - `1`：`llm.stream_answer` 传 `extra_body={"thinking": {"type": "enabled"}}`，纯文字与带图两条路径都生效。
- **只影响最终回答 `llm.stream_answer`**；以下辅助调用保持固定关思考（有各自守卫）：
  - `retrieval._generate_hyde`（`max_tokens=200`）
  - `answerability`（`ANSWERABILITY_MAX_TOKENS` 默认 32）
  - `decompose`（`max_tokens=300`）
  - `vision.understand_images`（`IMAGE_VISION_MAX_TOKENS=400`）
- `.env.example` 增加开关说明；README 测试条数由 `sync_readme.py --write` 更新（1017 → 1020）。
- 修改文件（6 个）：`src/config.py`、`src/llm.py`、`.env.example`、`tests/test_config.py`、`tests/test_llm.py`、`README.md`。

## 二、设计与验证

- 为什么分开：HyDE/可答性/拆问/识图预算小，推理模型开思考会把 `max_tokens` 花在 reasoning 上、
  `content` 返回空串并静默降级（仓库 2026-10-06 实测，代码注释与测试均固定 disabled）；最终回答没有硬 `max_tokens`，
  对复杂多跳/图表推理题开思考可能提升质量，但首字延迟与 completion token 成本上升。
- 真实参数确认（阿里云百炼兼容端点 + `deepseek-v4.1-flash`）：
  - 省略 `extra_body` 与显式 `{"thinking":{"type":"enabled"}}` 均返回 `reasoning_content` 与 reasoning_tokens；
  - `{"thinking":{"type":"disabled"}}` 时 `reasoning_len=0`、completion tokens 明显更少。
  - `ANSWER_THINKING_ENABLED=1` 下真实调用 `stream_answer` 冒烟正常流式返回内容。
- TDD：
  - RED：先加 3 条测试——`tests/test_config.py` 2 条（默认关 / env=1 覆盖）失败（`ANSWER_THINKING_ENABLED` 不存在），
    `tests/test_llm.py` 1 条（开关为真时纯文字+带图都传 enabled）失败（仍收到 disabled）。
  - GREEN：实现后 `test_config.py` 17 passed、`test_llm.py` 32 passed。
  - 突变确认：默认值由 `0` 改 `1` → `test_answer_thinking_is_off_by_default` 红；`stream_answer` 硬编码 `disabled`
    → `test_stream_answer_thinking_can_be_enabled_for_final_answer` 红；均恢复并复绿。
  - 辅助调用守卫回归：`test_retrieval.py` 50 passed、`test_answerability.py` 23 passed、`test_decompose.py` 33 passed、
    `test_vision.py` 12 passed（均断言 `extra_body={"thinking":{"type":"disabled"}}`）。
- 合并结果与发版前全量：`.venv/Scripts/python.exe scripts/verify.py` → 三行全 PASS，**1020 passed**，
  README 同步 rc=0（仅 1 条既有 chromadb DeprecationWarning）。

## 三、合并与 v1.5.1 发版

| 项目 | 实测 |
| --- | --- |
| PR | **#7**（https://github.com/HluckyRing/RAGFlow/pull/7）MERGED；PR CI `test` pass 2m34s（run `51385281408`） |
| 合并提交 | **`29e53aa`**（`Merge pull request #7 from HluckyRing/feat/answer-thinking-toggle`，`2026-12-23T16:47:13Z`） |
| 合并结果验证（AGENTS §6 ①） | `main@29e53aa` 干净树：`scripts/verify.py` 退出码 0，三行 PASS，**1020 passed**；main push CI `51385940279` success |
| 分支清理 | 本地 + 远端 `feat/answer-thinking-toggle` 已删除；`git fetch --prune` |
| 发版提交 | **`3d09d44`** `build(发布): v1.5.1——最终回答思考开关 ANSWER_THINKING_ENABLED（默认关）`（`pyproject.toml` 1.5.0→1.5.1 + `docs/release-notes-1.5.1.md` **2352 字符**） |
| 发版前预检 | `scripts/check_release_notes.py --tag v1.5.1` 通过；本地 `python -m build --wheel` 得 `ragflow-1.5.1-py3-none-any.whl`（38 entries、METADATA Version 1.5.1、config/llm 含 `ANSWER_THINKING_ENABLED`）；全量 `verify.py` 三行 PASS / 1020 passed |
| 标签 | annotated tag **`v1.5.1`**（tag 对象 `0aa5865` → 提交 `3d09d44`），已推；`git ls-remote --tags` 核对 tag 与 peeled commit 一致 |
| Release workflow | run **`51387016590`**：success（13 s，`publish.yml`，ubuntu-latest） |
| GitHub Release | **Latest**（`gh release list` 首行）、非 draft、非 prerelease、`publishedAt 2026-12-23T16:52:42Z`、作者 `github-actions[bot]`；URL：https://github.com/HluckyRing/RAGFlow/releases/tag/v1.5.1 |
| Release 正文 | 与 `docs/release-notes-1.5.1.md` 逐字一致（2352 字符，`matches=True`），非 `Full Changelog` |
| 附件 | `ragflow-1.5.1-py3-none-any.whl` **824,054 字节**；实下载回读：38 entries、METADATA Version **1.5.1**、包内 `src/config.py`/`src/llm.py` 含 `ANSWER_THINKING_ENABLED` 与 enabled/disabled 两分支 |
| main push CI | run **`51386938588`**：completed / **success**（2m36s） |

## 四、使用与升级注意

- 默认行为不变，普通升级无需改 `.env`；要在复杂题尝试思考：`.env` 写 `ANSWER_THINKING_ENABLED=1` 并重启服务。
- 代价是首字延迟与 completion token（含 reasoning tokens）上升；建议先用少量代表题对比开/关再决定是否常开。
- 无接口/状态/数据迁移；回退 `v1.5.0` 时删掉或设回 `ANSWER_THINKING_ENABLED=0` 即可。
- 模型需支持 `extra_body={"thinking":{"type": ...}}` 兼容参数；本次冒烟使用阿里云百炼兼容端点 + `deepseek-v4.1-flash`。

## 五、未做 / 后续

- **待验证项（已登记，暂缓）**：`ANSWER_THINKING_ENABLED` 开 vs 关的答案质量 A/B 尚未做。
  - 当前默认 `0`（关，行为同 v1.5.0），不阻塞使用；只有在准备把默认值改成 `1` 或对外推荐常开前才**必须**补测。
  - 口径：10–20 条代表题（多跳 / 图表+知识库 / 计算 / 应拒答 / 部分可答），固定同一份检索 context，
    只切换 `ANSWER_THINKING_ENABLED=0/1`；对比答案正确率与完整性、拒答是否正确、来源引用、首字延迟、总耗时、
    reasoning+completion tokens；结论只用于决定默认值或推荐场景。
- v1.5.0 会话日志 §五记录的其余延后 Minor 不变，仍不阻塞本小版本；后续若要评估开思考收益，可再做 A/B 脚本。
