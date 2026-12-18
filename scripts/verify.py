#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""一键验证：环境自检 → README 同步检查 → pytest → 汇总留档（退出码 0/1/2）。

为什么要有它（2026-12-18）
-------------------------
验证链本来就有，但散在三处口径里：`AGENTS.md` 第 2 节（用项目 venv 的 python 跑 pytest）、
`.github/workflows/ci.yml`（pytest + `sync_readme.py --check` 两步）、
以及「本机得有 node，否则 `tests/test_frontend_render.py` 整组 skip、前端真渲染守卫等于没跑」
——最后这条没有任何地方会提醒你。每一步都靠记性，漏了 `sync_readme.py --write` 就等 CI 红，
没 node 还以为前端守卫绿了。

这个脚本把固定动作压成一条命令，并把每次验证的完整输出留成证据文件（写 `%TEMP%`，不入库）：

    .venv\\Scripts\\python.exe scripts/verify.py                    # 全量：等价 CI 两步 + 环境自检
    .venv\\Scripts\\python.exe scripts/verify.py --tests tests/test_image_question.py
    .venv\\Scripts\\python.exe scripts/verify.py --no-readme-check  # 迭代中途只跑测试

退出码：0 全部通过 / 1 有阶段失败 / 2 输入不合法（例如 `--tests` 指向不存在的文件）。
"""
import argparse
import importlib.util
import os
import platform
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# 缺任何一个都说明「你用的不是项目 venv」或「没装 requirements-dev.txt」
REQUIRED_MODULES = ("fastapi", "chromadb", "openai", "pytest")

# pytest 汇总行的计数。顺序固定：先 passed，再 failed / skipped / errors
SUMMARY_PATTERNS = (
    ("passed", re.compile(r"(\d+) passed")),
    ("failed", re.compile(r"(\d+) failed")),
    ("skipped", re.compile(r"(\d+) skipped")),
    ("errors", re.compile(r"(\d+) errors?")),
)

# 子进程输出一律按 UTF-8 解码：Windows 默认 locale 是 cp936，一旦外部设了
# PYTHONIOENCODING=utf-8（或 CI 跑在 UTF-8 locale 上），父进程按 locale 解码就会在
# 读取线程里 UnicodeDecodeError，表现成「0 passed rc=1」的假失败。
# errors="replace" 兜底：坏字节不许把整条验证链炸掉。
TEXT_KWARGS = {"text": True, "encoding": "utf-8", "errors": "replace"}


def _python_env():
    """给 Python 子进程强制 UTF-8 stdio，跟父进程的 UTF-8 解码对齐。

    不设的话 Windows 下子进程按 cp936 输出中文，父进程按 UTF-8 读成乱码，
    失败证据就不可读了。
    """
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def probe_node(runner=subprocess.run):
    """node 在不在。没有它 `tests/test_frontend_render.py` 整组 skip —— 这是最隐蔽的假绿。"""
    try:
        proc = runner(["node", "--version"], capture_output=True, timeout=15, **TEXT_KWARGS)
    except Exception:
        return None
    version = (proc.stdout or "").strip()
    return version if proc.returncode == 0 and version else None


def missing_modules():
    """缺哪些必需依赖（空列表 = 项目 venv 就绪）。"""
    return [name for name in REQUIRED_MODULES if importlib.util.find_spec(name) is None]


def parse_pytest_summary(text):
    """从 pytest 输出里抠最后一个汇总行的数字；抠不到就返回全 0。

    退出码 0 但 passed=0 也按失败处理（见 `run_verification`）：宁可红，不给假绿。
    """
    counts = {"passed": 0, "failed": 0, "skipped": 0, "errors": 0}
    for line in reversed((text or "").strip().splitlines()):
        line = line.strip()
        if not any(key in line for key in ("passed", "failed", "skipped", "error")):
            continue
        if "warning" in line and "passed" not in line and "failed" not in line:
            continue
        for key, pattern in SUMMARY_PATTERNS:
            match = pattern.search(line)
            if match:
                counts[key] = int(match.group(1))
        if any(counts.values()):
            break
    return counts


def _counts_text(counts):
    """把统计字典压成一行证据文案。"""
    parts = [f"{counts['passed']} passed"]
    for key, label in (("failed", "failed"), ("skipped", "skipped"), ("errors", "errors")):
        if counts[key]:
            parts.append(f"{counts[key]} {label}")
    return ", ".join(parts)


def git_evidence():
    """当前 HEAD / 分支 / 脏文件数——写进证据行，事后能对账「当时验的是哪棵树」。"""
    try:
        def _run(args):
            return subprocess.run(args, capture_output=True, cwd=str(ROOT), timeout=15,
                                  **TEXT_KWARGS)

        head = _run(["git", "rev-parse", "--short", "HEAD"]).stdout.strip()
        branch = _run(["git", "branch", "--show-current"]).stdout.strip()
        status = _run(["git", "status", "--porcelain"]).stdout
        dirty = len([line for line in status.splitlines() if line.strip()])
        return f"{branch or 'detached'}@{head or '?'} (dirty {dirty})"
    except Exception:
        return "git unavailable"


def run_verification(argv=None, runner=subprocess.run, node_probe=None,
                     python_exe=None, log_dir=None, out=print):
    """跑完整条验证链，返回退出码。`runner` / `node_probe` / `log_dir` 可注入（测试用）。"""
    parser = argparse.ArgumentParser(
        prog="verify.py",
        description="一键验证：环境自检 → README 同步检查 → pytest → 汇总（证据写 %%TEMP%%/ragflow-verify）",
    )
    parser.add_argument("--tests", nargs="+", metavar="PATH",
                        help="只跑这些测试路径（迭代中途用；默认整包 tests/）")
    parser.add_argument("--no-readme-check", action="store_true",
                        help="跳过 README 同步检查（只跑 pytest 时用）")
    parser.add_argument("--log-dir", default=None, help="证据日志目录（默认 %%TEMP%%/ragflow-verify）")
    args = parser.parse_args(argv)

    if args.tests:
        missing_paths = [path for path in args.tests if not (ROOT / path).exists()]
        if missing_paths:
            out("::error::--tests 指向的路径不存在：" + ", ".join(missing_paths))
            return 2

    python_exe = python_exe or sys.executable
    log_dir = Path(args.log_dir) if args.log_dir else (
        Path(log_dir) if log_dir else Path(tempfile.gettempdir()) / "ragflow-verify")
    log_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    log_path = log_dir / f"verify-{stamp}.log"

    transcript = []

    def say(text=""):
        transcript.append(text)
        out(text)

    started = time.time()
    say(f"== verify @ {stamp} ==")
    say(f"repo    : {ROOT}")
    say(f"python  : {python_exe} ({platform.python_version()})")
    say(f"git     : {git_evidence()}")
    say()

    results = []   # [(阶段名, 是否通过, 说明)]

    # ── 1/3 环境自检 ──────────────────────────────────────────────
    missing = missing_modules()
    if missing:
        say(f"[1/3] 环境自检  FAIL  缺依赖：{', '.join(missing)}")
        say(f"      修复：\"{python_exe}\" -m pip install -r requirements-dev.txt")
        say("      提示：系统 python（3.14）没装这些包，请用项目 .venv 里的 python。")
        results.append(("环境自检", False, f"缺依赖：{', '.join(missing)}"))
        node_note = "未检查（环境已失败）"
    else:
        node = (node_probe or probe_node)()
        if node is None:
            say("[1/3] 环境自检  PASS（警告：没找到 node —— tests/test_frontend_render.py 会整组 skip，"
                "前端真渲染守卫等于没跑）")
            node_note = "node 缺失（前端渲染守卫会 skip）"
        else:
            say(f"[1/3] 环境自检  PASS（node {node}）")
            node_note = f"node {node}"
        results.append(("环境自检", True, node_note))

    if not missing:
        # ── 2/3 README 同步检查 ────────────────────────────────────
        if args.no_readme_check:
            say("[2/3] README 同步  SKIP（--no-readme-check）")
            results.append(("README 同步", True, "SKIP（--no-readme-check）"))
        else:
            cmd = [python_exe, str(ROOT / "scripts" / "sync_readme.py"), "--check"]
            proc = runner(cmd, capture_output=True, cwd=str(ROOT), env=_python_env(),
                          **TEXT_KWARGS)
            output = ((proc.stdout or "") + (proc.stderr or "")).strip()
            readme_ok = proc.returncode == 0
            say(f"[2/3] README 同步  {'PASS' if readme_ok else 'FAIL'}")
            if output:
                say(_indent(output))
            if not readme_ok:
                say(f"      修复：\"{python_exe}\" scripts/sync_readme.py --write"
                    " 然后看 git diff 再提交")
            results.append(("README 同步", readme_ok, f"rc={proc.returncode}"))

        # ── 3/3 pytest ────────────────────────────────────────────
        cmd = [python_exe, "-m", "pytest", "-q"] + list(args.tests or [])
        pytest_started = time.time()
        proc = runner(cmd, capture_output=True, cwd=str(ROOT), env=_python_env(),
                      **TEXT_KWARGS)
        output = ((proc.stdout or "") + (proc.stderr or "")).strip()
        counts = parse_pytest_summary(output)
        pytest_ok = proc.returncode == 0
        zero_passed = pytest_ok and counts["passed"] == 0
        if zero_passed:
            # 退出码 0 却一条 passed 都没解析到（输出格式变了 / 全 skip / 没真跑到用例）：
            # 判失败，否则「前端真渲染守卫整组 skip」这类假绿会被报成 PASS。
            pytest_ok = False
            say("      警告：pytest 退出码为 0，但没解析到 passed 条数"
                "（输出格式变了或没有真跑到用例）—— 按失败处理")
        say(f"[3/3] pytest      {'PASS' if pytest_ok else 'FAIL'}"
            f"（{_counts_text(counts)}，{time.time() - pytest_started:.1f} s）")
        if output:
            say(_indent(output))
        detail = f"{_counts_text(counts)} rc={proc.returncode}"
        if zero_passed:
            detail += "（未解析到 passed，按失败处理）"
        results.append(("pytest", pytest_ok, detail))

    all_ok = all(passed for _name, passed, _detail in results)
    say()
    say("== 汇总 ==" + ("  全部通过" if all_ok else "  有失败，见上方 [FAIL] 阶段"))
    for name, passed, detail in results:
        say(f"  {'PASS' if passed else 'FAIL'}  {name:<10s} {detail}")
    say(f"  总耗时 {time.time() - started:.1f} s；证据日志 -> {log_path}")

    try:
        log_path.write_text("\n".join(transcript) + "\n", encoding="utf-8")
    except OSError as exc:            # 日志写不进去不该掩盖验证结果，但要让人看见
        out(f"::warning::证据日志写入失败：{exc}")
    return 0 if all_ok else 1


def _indent(text, prefix="      "):
    return "\n".join(prefix + line for line in text.splitlines())


def main(argv=None):
    return run_verification(argv)


if __name__ == "__main__":
    sys.exit(main())
