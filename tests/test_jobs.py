"""What a job says while it runs, and how it ends."""

import os
import time
from importlib.util import find_spec

import pytest

from colab_jobs import CodeFailed, JobFailed, Machine, remote


def test_each_line_is_given_once_and_whole(machine, write):
    script = write(
        "import sys, time\n"
        "for n in range(4):\n"
        "    sys.stdout.write('zeile grö'); sys.stdout.flush(); time.sleep(0.15); print('ße', n)\n"
        "print(); print('no newline at the end', end='')"
    )
    lines = list(machine.start(script).follow(every=0.1))
    assert lines == [*(f"zeile größe {n}" for n in range(4)), "", "no newline at the end"]


def test_of_a_progress_bar_only_the_last_state_is_shown(machine, write):
    script = write("for n in range(200): print(f'\\r{n / 2:.0f}%', end='')\nprint('\\r100%')\n")
    assert list(machine.start(script).follow())[-1] == "100%"
    assert len(list(machine.start(script).follow())) <= 2


def test_a_long_log_comes_in_parts(machine, write):
    script = write("for n in range(30000): print('line', n)\nprint('x' * 200000)")
    lines = list(machine.start(script).follow())
    assert lines[:30000] == [f"line {n}" for n in range(30000)]
    assert "".join(lines[30000:]) == "x" * 200000


@pytest.mark.parametrize(
    ("code", "says", "exit_code"),
    [
        ("raise SystemExit(3)", "job.py ended with code 3", 3),
        ("1 / 0", "job.py ended with code 1", 1),
        ("import os; os.kill(os.getpid(), 9)", "job.py ended with code 137. A script that", 137),
        ("import os; os.killpg(0, 9)", "job.py was killed. A script that needs too much", None),
    ],
)
def test_how_a_script_ends_is_said(machine, write, code, says, exit_code):
    with pytest.raises(JobFailed, match=says) as error:
        machine.run(write(code), output=str)
    assert error.value.exit_code == exit_code


def test_a_script_finds_its_files_arguments_and_neighbours(machine, write):
    write("name = 'neighbour'", "helper.py")
    script = write("import sys, helper; print(sys.argv[1:], helper.name, sys.stdin.read() == '')")
    machine.put("helper.py")
    lines = []
    machine.run(script, "--a b", "c'd", output=lines.append)
    assert lines == ["['--a b', \"c'd\"] neighbour True"]


def test_a_stopped_job_ends_with_all_that_it_started(machine, write):
    stubborn = "import signal, time; signal.signal(15, signal.SIG_IGN); print('up'); time.sleep(60)"
    script = write(
        "import os, subprocess, sys, time\n"
        f"child = subprocess.Popen([sys.executable, '-uc', {stubborn!r}])\n"
        "print(child.pid)\n"
        "time.sleep(60)"
    )
    job = machine.start(script)
    lines = job.follow(every=0.2)
    child = int(next(lines))
    assert next(lines) == "up"
    job.stop(grace=0.3)
    job.stop()
    assert job.is_over
    assert list(lines) == []
    time.sleep(0.2)
    with pytest.raises(ProcessLookupError):
        os.kill(child, 0)
    with pytest.raises(JobFailed, match="was killed"):
        job.check()


def test_stopping_a_job_that_has_ended_keeps_its_result(machine, write):
    job = machine.start(write("raise SystemExit(6)"))
    time.sleep(0.5)
    job.stop()
    assert job.exit_code == 6


def test_leaving_the_machine_ends_its_jobs(folder, write):
    with Machine(backend="local") as machine:
        job = machine.start(write("import os, time; print(os.getpid()); time.sleep(60)"))
        number = int(next(job.follow(every=0.2)))
    with pytest.raises(ProcessLookupError):
        os.kill(number, 0)


def test_a_job_that_has_ended_is_never_signalled(tmp_path, monkeypatch):
    """Its number may belong to another program by now."""
    (tmp_path / "pid").write_text(str(os.getpid()))
    (tmp_path / "exit").write_text("5")
    monkeypatch.setattr(os, "killpg", lambda *_: pytest.fail("sent a signal"))
    assert remote.stop(str(tmp_path), grace=1) == 5


BUILD = """
import zipfile
def build_wheel(folder, *_):
    name, info = "tiny_test_package-1-py3-none-any.whl", "tiny_test_package-1.dist-info/"
    with zipfile.ZipFile(f"{folder}/{name}", "w") as wheel:
        wheel.write("tiny_test_package.py")
        about = "Metadata-Version: 2.1\\nName: tiny-test-package\\nVersion: 1\\n"
        wheel.writestr(info + "METADATA", about)
        wheel.writestr(info + "WHEEL", "Wheel-Version: 1.0\\nTag: py3-none-any\\n")
        wheel.writestr(info + "RECORD", "")
    return name
"""
PROJECT = """
[project]
name = "tiny-test-package"
version = "1"
[build-system]
requires = []
build-backend = "build"
backend-path = ["."]
"""


@pytest.mark.skipif(not find_spec("ensurepip"), reason="Debian's Python comes without it")
def test_packages_are_installed_for_the_script_and_not_here(machine, write, tmp_path):
    """The package is built from a folder, so the test needs no network."""
    package = tmp_path / "package"
    package.mkdir()
    (package / "tiny_test_package.py").write_text("word = 'installed'")
    (package / "pyproject.toml").write_text(PROJECT)
    (package / "build.py").write_text(BUILD)
    machine.install(str(package))
    lines = []
    machine.run(write("import tiny_test_package as t; print(t.word)"), output=lines.append)
    assert lines == ["installed"]
    with pytest.raises(ImportError):
        __import__("tiny_test_package")
    with pytest.raises(CodeFailed, match="SystemExit"):
        machine.install(str(tmp_path / "no-such-package"))
