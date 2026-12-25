"""The contract that every backend keeps, and how a backend is found."""

import os
import subprocess
from importlib.metadata import EntryPoint, EntryPoints

import pytest
from documents import example

from colab_jobs import CodeFailed, ColabJobsError, ConnectionLost, Hardware, backend
from colab_jobs.colab import Colab
from colab_jobs.local import Local

SSH = example("docs/extending.md", 0)["Ssh"]
BACKENDS = [Local, Colab, SSH]


@pytest.fixture(params=BACKENDS)
def running(request, tmp_path, monkeypatch):
    """A machine of each backend. Google's command and ssh are stand-ins."""
    if request.param is Colab:
        request.getfixturevalue("fake")
    if request.param is SSH:
        (tmp_path / "ssh").write_text('#!/bin/sh\nexec sh -c "$2"\n')
        (tmp_path / "ssh").chmod(0o700)
        monkeypatch.setenv("PATH", str(tmp_path), prepend=os.pathsep)
        monkeypatch.setattr(SSH, "home", str(tmp_path / "home with a space"))
    machine = request.param("one")
    machine.start(Hardware())
    yield machine
    machine.stop()


def test_a_machine_runs_until_it_is_stopped(running):
    assert running.running()
    running.stop()
    assert not running.running()
    running.stop()


def test_starting_it_again_changes_nothing(running):
    running.execute(f"open({running.home + '/mark'!r}, 'w').close()", 10)
    again = type(running)("one") if not isinstance(running, Local) else running
    again.start(Hardware())
    asked = f"import os; print(os.path.exists({running.home + '/mark'!r}))"
    assert again.execute(asked, 10).strip() == "True"


def test_code_returns_what_it_prints(running):
    assert running.execute("print('grüße', 6 * 7)\nprint('two')", 10).strip() == "grüße 42\ntwo"
    assert running.execute("x = 1", 10).strip() == ""


def test_code_that_fails_says_how(running):
    with pytest.raises(CodeFailed, match="ZeroDivisionError: division by zero") as error:
        running.execute("print('before')\n1 / 0", 10)
    assert "line 2" in error.value.traceback
    with pytest.raises(CodeFailed, match="SyntaxError"):
        running.execute("1 +", 10)
    with pytest.raises(CodeFailed, match="SystemExit: 0"):
        running.execute("raise SystemExit(0)", 10)
    assert running.execute("print(1)", 10).strip() == "1"


def test_code_that_takes_too_long_is_a_lost_connection(running):
    with pytest.raises(ConnectionLost):
        running.execute("import time; time.sleep(20)", 0.3)


def test_files_go_to_and_fro_as_they_are(running, tmp_path):
    source = tmp_path / "a file.bin"
    source.write_bytes(bytes(range(256)) + b"\r\n\n")
    running.upload(source, f"{running.home}/some 'name")
    running.download(f"{running.home}/some 'name", tmp_path / "back")
    assert (tmp_path / "back").read_bytes() == source.read_bytes()


def test_a_file_that_is_not_there_is_an_error(running, tmp_path):
    with pytest.raises((ColabJobsError, OSError)):
        running.download(f"{running.home}/none", tmp_path / "back")


def test_the_built_in_backends_are_found_like_any_other():
    assert backend.names() == ["colab", "local"]
    assert backend.load("colab") is Colab
    with pytest.raises(ColabJobsError, match="no backend is called 'moon': there is colab, local"):
        backend.load("moon")


def test_a_broken_backend_names_itself(monkeypatch):
    broken = EntryPoints([EntryPoint("sick", "no_such_module:Sick", backend.GROUP)])
    monkeypatch.setattr(backend, "entry_points", lambda **wanted: broken.select(**wanted))
    with pytest.raises(ColabJobsError, match="'sick' does not load: No module named"):
        backend.load("sick")


def test_a_backend_without_a_drive_says_so(tmp_path):
    with pytest.raises(ColabJobsError, match="Ssh has no Google Drive"):
        SSH("one").mount_drive()


def test_a_python_without_pip_says_what_is_missing(monkeypatch):
    def create(*_, **__):
        raise subprocess.CalledProcessError(1, "ensurepip")

    monkeypatch.setattr("colab_jobs.local.venv.create", create)
    machine = Local("one")
    machine.start(Hardware())
    with pytest.raises(ColabJobsError, match="sudo apt install python3-venv"):
        machine.install(["x"])
    machine.stop()
