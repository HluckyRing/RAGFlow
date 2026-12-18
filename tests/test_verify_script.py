# -*- coding: utf-8 -*-
"""`scripts/verify.py` 的守卫：一键验证本身也要有人守，否则它会静默退化成「永远绿」。

为什么要有它（2026-12-18）
-------------------------
`verify.py` 把「环境自检 → README 同步 → pytest」串成一条命令，它的每一种失败分支都对应一种
真实事故：缺依赖（用错 python）、README 漂移（忘了 `sync_readme --write` 等 CI 红）、pytest 红、
以及没有 node 导致前端真渲染守卫整组 skip（最隐蔽的假绿）。这里的用例用假 runner 把这些分支
各跑一遍 —— 不真起 pytest，套件自己才不会被自己拖慢。
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class FakeProc:
    """subprocess.CompletedProcess 的最小替身：脚本只读 returncode / stdout / stderr。"""

    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def _fake_runner(calls, responses):
    """按命令里的关键词返回预设结果，同时记下每次调用（命令行 + kwargs）。"""
    def runner(cmd, **kwargs):
        calls.append((list(cmd), kwargs))
        joined = " ".join(str(part) for part in cmd)
        for key, proc in responses.items():
            if key in joined:
                return proc
        return FakeProc()
    return runner


def test_parse_pytest_summary_reads_green_red_and_error_lines():
    from scripts import verify

    green = verify.parse_pytest_summary("....\n963 passed, 1 warning in 105.84s (0:01:45)\n")
    assert green == {"passed": 963, "failed": 0, "skipped": 0, "errors": 0}

    red = verify.parse_pytest_summary("F\n1 failed, 962 passed, 1 skipped, 1 warning in 20.1s\n")
    assert (red["failed"], red["passed"], red["skipped"]) == (1, 962, 1)

    errored = verify.parse_pytest_summary("E\n2 errors in 0.5s\n")
    assert errored["errors"] == 2

    assert verify.parse_pytest_summary("") == {"passed": 0, "failed": 0, "skipped": 0, "errors": 0}


def test_green_run_checks_readme_and_pytest_and_writes_evidence_log(tmp_path):
    from scripts import verify

    calls = []
    runner = _fake_runner(calls, {
        "sync_readme.py": FakeProc(0, "README 与仓库一致"),
        "pytest": FakeProc(0, "963 passed, 1 warning in 1.0s\n"),
    })
    rc = verify.run_verification([], runner=runner, node_probe=lambda: "v24.18.0",
                                 python_exe="PY", log_dir=tmp_path)
    assert rc == 0

    # README 同步检查在 pytest 之前跑，且 pytest 是整包（不带 --tests 时不传任何路径）
    joined = [" ".join(cmd) for cmd, _kw in calls]
    readme_index = next(i for i, j in enumerate(joined) if "sync_readme.py --check" in j)
    pytest_index = next(i for i, j in enumerate(joined) if "pytest" in j)
    assert readme_index < pytest_index
    assert calls[pytest_index][0] == ["PY", "-m", "pytest", "-q"]

    # 证据日志落在给定目录，里面能看到统计与 git 上下文
    logs = list(tmp_path.glob("verify-*.log"))
    assert len(logs) == 1
    text = logs[0].read_text(encoding="utf-8")
    assert "963 passed" in text
    assert "node v24.18.0" in text
    assert "git     :" in text


def test_pytest_failure_makes_verify_red(tmp_path, capsys):
    from scripts import verify

    runner = _fake_runner([], {
        "sync_readme.py": FakeProc(0, ""),
        "pytest": FakeProc(1, "1 failed, 962 passed in 2.0s\n"),
    })
    rc = verify.run_verification([], runner=runner, node_probe=lambda: "v24",
                                 python_exe="PY", log_dir=tmp_path)
    assert rc == 1
    out = capsys.readouterr().out
    assert "[3/3] pytest      FAIL" in out
    assert "1 failed" in out
    assert "有失败" in out


def test_readme_drift_makes_verify_red_and_says_how_to_fix(tmp_path, capsys):
    from scripts import verify

    runner = _fake_runner([], {
        "sync_readme.py": FakeProc(1, "README 的自动生成块与仓库不一致"),
        "pytest": FakeProc(0, "963 passed in 1.0s\n"),
    })
    rc = verify.run_verification([], runner=runner, node_probe=lambda: "v24",
                                 python_exe="PY", log_dir=tmp_path)
    assert rc == 1
    out = capsys.readouterr().out
    assert "[2/3] README 同步  FAIL" in out
    assert "sync_readme.py --write" in out, "红了必须告诉人怎么修"


def test_tests_flag_narrows_pytest_and_no_readme_check_skips_sync(tmp_path):
    from scripts import verify

    calls = []
    runner = _fake_runner(calls, {"pytest": FakeProc(0, "33 passed in 0.5s\n")})
    rc = verify.run_verification(
        ["--tests", "tests/test_image_question.py", "--no-readme-check"],
        runner=runner, node_probe=lambda: "v24", python_exe="PY", log_dir=tmp_path)
    assert rc == 0

    pytest_call = next(cmd for cmd, _kw in calls if "pytest" in " ".join(cmd))
    assert pytest_call[-1] == "tests/test_image_question.py"
    assert not any("sync_readme" in " ".join(cmd) for cmd, _kw in calls), \
        "--no-readme-check 必须真的不跑 sync_readme.py"


def test_missing_node_warns_but_does_not_fail(tmp_path, capsys):
    from scripts import verify

    runner = _fake_runner([], {
        "sync_readme.py": FakeProc(0, ""),
        "pytest": FakeProc(0, "963 passed in 1.0s\n"),
    })
    rc = verify.run_verification([], runner=runner, node_probe=lambda: None,
                                 python_exe="PY", log_dir=tmp_path)
    assert rc == 0, "没 node 只会让前端渲染守卫 skip，不该把整次验证判失败"
    out = capsys.readouterr().out
    assert "没找到 node" in out and "skip" in out


def test_missing_dependency_fails_before_running_anything(tmp_path, monkeypatch, capsys):
    from scripts import verify

    monkeypatch.setattr(verify, "missing_modules", lambda: ["chromadb"])
    calls = []
    runner = _fake_runner(calls, {})
    rc = verify.run_verification([], runner=runner, node_probe=lambda: "v24",
                                 python_exe="PY", log_dir=tmp_path)
    assert rc == 1
    assert calls == [], "缺依赖时不该继续跑 README 检查或 pytest"
    out = capsys.readouterr().out
    assert "chromadb" in out and "requirements-dev.txt" in out


def test_unknown_test_path_is_rejected_with_exit_code_two(tmp_path):
    from scripts import verify

    calls = []
    rc = verify.run_verification(["--tests", "tests/does_not_exist.py"],
                                 runner=_fake_runner(calls, {}), node_probe=lambda: "v24",
                                 python_exe="PY", log_dir=tmp_path)
    assert rc == 2
    assert calls == [], "路径不存在时不该跑任何阶段"


def test_every_subprocess_call_pins_utf8_decoding(tmp_path, monkeypatch):
    """最终审查 I6：4 处 subprocess.run 都必须显式按 UTF-8 解码（+ errors="replace"）。

    只靠 `text=True` 会按父进程 locale（Windows 上是 cp936）解码；外部设了
    `PYTHONIOENCODING=utf-8` 时子进程输出 UTF-8，父进程 reader 线程直接
    UnicodeDecodeError → `proc.stdout is None`、`0 passed rc=1` 的假失败。
    变异确认：删掉任意一处 `encoding="utf-8"`，本用例必须变红。
    """
    from scripts import verify

    seen = []

    def fake_run(cmd, **kwargs):
        seen.append((list(cmd), kwargs))
        return FakeProc(0, "ok")

    # probe_node 的默认参数在 import 时就绑定了 subprocess.run，必须显式注入 runner
    verify.probe_node(runner=fake_run)
    # git_evidence 内部每次调用时查 verify.subprocess.run
    monkeypatch.setattr(verify.subprocess, "run", fake_run)
    verify.git_evidence()
    assert len(seen) >= 2, "probe_node / git_evidence 都应该真跑过子进程"

    calls = []
    runner = _fake_runner(calls, {
        "sync_readme.py": FakeProc(0, "一致"),
        "pytest": FakeProc(0, "3 passed in 0.1s\n"),
    })
    rc = verify.run_verification([], runner=runner, node_probe=lambda: "v24",
                                 python_exe="PY", log_dir=tmp_path)
    assert rc == 0
    seen.extend(calls)

    for cmd, kwargs in seen:
        assert kwargs.get("encoding") == "utf-8", f"{cmd} 没指定 encoding=utf-8"
        assert kwargs.get("errors") == "replace", f"{cmd} 没指定 errors=replace"

    # 两个 Python 子进程（sync_readme / pytest）还要强制子进程自己输出 UTF-8，
    # 否则正常环境下中文证据会被按 UTF-8 读成乱码
    python_calls = [(cmd, kw) for cmd, kw in calls
                    if "sync_readme.py" in " ".join(cmd) or "pytest" in " ".join(cmd)]
    assert len(python_calls) == 2
    for cmd, kwargs in python_calls:
        assert kwargs.get("env", {}).get("PYTHONIOENCODING") == "utf-8", f"{cmd} 子进程没强制 UTF-8"


def test_zero_parsed_passed_with_exit_code_zero_is_failed(tmp_path, capsys):
    """退出码 0 但一条 passed 都没解析到（全 skip / 输出格式变了 / 没跑到用例）按失败处理。"""
    from scripts import verify

    runner = _fake_runner([], {
        "sync_readme.py": FakeProc(0, ""),
        "pytest": FakeProc(0, "34 skipped in 0.2s\n"),
    })
    rc = verify.run_verification([], runner=runner, node_probe=lambda: "v24",
                                 python_exe="PY", log_dir=tmp_path)
    assert rc == 1, "0 passed 的 rc=0 不许被报成 PASS"
    out = capsys.readouterr().out
    assert "[3/3] pytest      FAIL" in out
    assert "0 passed" in out
    assert "没解析到 passed" in out


def test_verify_script_is_documented_in_readme_and_agents():
    """接线守卫：README 的结构树（sync_readme 生成）与 AGENTS.md 的命令表都得提到它。"""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "verify.py" in readme
    assert "scripts/verify.py" in agents

    # 能被 python 当脚本跑起来（--help 退出码 0），而不是只有文件存在。
    # 用 sys.executable：CI 在 ubuntu 上跑，没有 .venv/Scripts/python.exe 这个 Windows 路径。
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "verify.py"), "--help"],
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          cwd=str(ROOT), timeout=60)
    assert proc.returncode == 0, proc.stderr
    assert "--tests" in proc.stdout and "--no-readme-check" in proc.stdout
