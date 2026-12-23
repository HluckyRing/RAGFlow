# v1.5.1 — 最终回答思考开关 `ANSWER_THINKING_ENABLED`（默认关）

> 一个小版本增量：给最终回答生成（`llm.stream_answer`）增加独立的思考开关，**默认行为与 v1.5.0
> 完全一致（关思考）**。识图（`vision.understand_images`）、HyDE、可答性判断、拆问仍固定关思考，
> 不受这个开关影响。无接口契约、消息结构或状态迁移，回退：退到 `v1.5.0`。

## 亮点

### 最终回答可独立开关思考

- 新增环境变量 `ANSWER_THINKING_ENABLED`（默认 `0` = 关）：
  - `0`：`stream_answer` 显式传 `{"thinking": {"type": "disabled"}}`，与 v1.5.0 行为一致；
  - `1`：`stream_answer` 显式传 `{"thinking": {"type": "enabled"}}`，纯文字与带图两条路径都生效。
- 只影响 `llm.stream_answer` 这一处；辅助调用保持固定关思考：
  - `retrieval._generate_hyde`（`max_tokens=200`）
  - `answerability`（`ANSWERABILITY_MAX_TOKENS` 默认 32）
  - `decompose`（`max_tokens=300`）
  - `vision.understand_images`（`IMAGE_VISION_MAX_TOKENS=400`）
- 为什么分开：辅助调用预算小，推理模型开思考会把输出预算吃在 `reasoning_content` 上、`content` 变空串
  并静默降级（仓库 2026-10-06 实测，代码内有注释与守卫）；最终回答没有硬 `max_tokens` 上限，
  思考是否值得取决于题型——可以用这个开关按需对比质量、首字延迟与 token 成本。

### 配置说明

```dotenv
# 默认关（与 v1.5.0 一致）
# ANSWER_THINKING_ENABLED=0
# 需要尝试复杂题思考时再开；改后需重启服务
ANSWER_THINKING_ENABLED=1
```

`.env.example` 已同步说明；README 测试条数由 `scripts/sync_readme.py --write` 更新为 **1020**。

## 验证

- TDD：先写 3 条新守卫并确认 RED，再实现转 GREEN：
  - `tests/test_config.py`：默认 `False`；env 设 `ANSWER_THINKING_ENABLED=1` 后 reload 为 `True`
  - `tests/test_llm.py`：开关为真时 `stream_answer` 的纯文字与带图两条路径都传
    `extra_body={"thinking": {"type": "enabled"}}`；既有守卫固定默认关路径传 `disabled`
- 突变确认：默认值改 `1` → 默认关守卫红；`stream_answer` 硬编码 `disabled` → 开启守卫红；均恢复后复绿。
- 现有辅助调用守卫继续全绿：`test_vision.py` / `test_retrieval.py`（HyDE）/ `test_answerability.py` /
  `test_decompose.py` 均断言其 `extra_body` 仍为 `{"thinking": {"type": "disabled"}}`。
- 真实 `deepseek-v4.1-flash` 冒烟：`ANSWER_THINKING_ENABLED=1` 时 `stream_answer` 正常流式返回内容。
- 合并结果 `main@29e53aa`（PR #7）：`.venv/Scripts/python.exe scripts/verify.py` → 退出码 0，
  三行全 PASS，**1020 passed**（环境自检 node v24.18.0 / README 同步 rc=0 / pytest 1020 passed）。
- PR #7 CI `test` pass 2m34s。

## 升级注意

1. 默认值保持关闭，普通升级**无需改 `.env`**。
2. 要在复杂问题上尝试思考：在 `.env` 加 `ANSWER_THINKING_ENABLED=1` 并重启服务；代价是首字延迟和
   completion token（含 reasoning tokens）上升。建议先用少量代表题对比开/关，再决定是否常开。
3. 不涉及数据库/状态文件变更；回退到 `v1.5.0` 时删掉或设回 `ANSWER_THINKING_ENABLED=0` 即可。

## 已知限制与延后项

- 本次只提供开关与守卫，尚未内置自动 A/B 评测脚本；开启后对复杂题质量的实际收益需要按语料自行测量。
- 模型必须支持 `extra_body={"thinking": {"type": ...}}` 这一兼容参数；本次真实冒烟使用阿里云百炼兼容端点 +
  `deepseek-v4.1-flash`。若更换为不识别该字段的供应商，需要同步调整调用参数。
- v1.5.0 会话日志 §五记录的其余延后 Minor 不变，仍不阻塞本小版本。
