"""The command, as a user types it."""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from colab_jobs.cli import main

LOCAL = ["run", "--backend", "local", "--every", "0.3"]


def test_a_whole_run(folder, write, capfd):
    write("1,2", "data.csv")
    write("def double(text): return text * 2", "helper.py")
    script = write(
        "import helper, os, sys\n"
        "print(helper.double(open('data.csv').read()), sys.argv[1:], os.environ['A'])\n"
        "os.mkdir('out'); open('out/model.pt', 'w').write('weights')\n"
    )
    code = main(
        [
            *(*LOCAL, "--send", "data.csv", "--send", "helper.py", "--fetch", "out"),
            *("--into", "got", "--env", "A=b=c", str(script), "--epochs", "3", "--gpu"),
        ]
    )
    assert code == 0
    shown = capfd.readouterr()
    assert shown.out == "1,21,2 ['--epochs', '3', '--gpu'] b=c\n"
    assert (folder / "got/out/model.pt").read_text() == "weights"
    said = [line.removeprefix("colab-jobs: ").split(" job-")[0] for line in shown.err.splitlines()]
    assert said == [
        *("getting the machine", "sending data.csv", "sending helper.py", "job.py runs on"),
        *("fetched got/out", "stopped"),
    ]


def test_a_failed_script_still_gives_its_files(folder, write, capfd):
    script = write("open('half', 'w').write('x'); print('at work'); raise SystemExit(7)")
    assert main([*LOCAL, "--fetch", "half", "--fetch", "whole", str(script)]) == 1
    shown = capfd.readouterr()
    assert shown.out == "at work\n"
    assert shown.err.endswith("colab-jobs: job.py ended with code 7\n")
    assert (folder / "half").exists()


def test_a_file_that_was_not_made_is_an_error(folder, write, capfd):
    assert main([*LOCAL, "--fetch", "whole", str(write("print(1)"))]) == 1
    assert "colab-jobs: there is no whole on job-" in capfd.readouterr().err


@pytest.mark.parametrize(
    ("arguments", "says"),
    [
        (["run", "none.py"], "no such file: none.py"),
        (["run", "--send", "none", "job.py"], "no such file or folder: none"),
        (["run", "--env", "NOT_SET_HERE", "job.py"], "write NOT_SET_HERE=VALUE"),
        (["run", "--every", "0", "job.py"], "600 at most"),
        (["run", "--backend", "moon", "job.py"], "invalid choice: 'moon'"),
        ([], "required: COMMAND"),
    ],
)
def test_a_wrong_command_starts_no_machine(fake, folder, write, capfd, arguments, says):
    write("print(1)")
    with pytest.raises(SystemExit) as error:
        main(arguments)
    assert error.value.code == 2
    assert says in capfd.readouterr().err
    assert fake.asked == []


def test_a_value_from_here_goes_along(folder, write, capfd, monkeypatch):
    monkeypatch.setenv("TOKEN", "secret")
    script = write("import os; print(os.environ['TOKEN'][::-1])")
    assert main([*LOCAL, "--env", "TOKEN", str(script)]) == 0
    assert capfd.readouterr().out == "terces\n"


def test_drive_and_hardware_are_asked_for(fake, folder, write, capfd):
    script = write("import os; print(os.getcwd().split('/drive/')[1])")
    options = [
        "--gpu",
        "T4",
        "--high-mem",
        "--drive",
        "my/project",
        "--name",
        "mine",
        "--every",
        "1",
    ]
    assert main(["run", *options, str(script)]) == 0
    assert capfd.readouterr().out == "MyDrive/my/project\n"
    assert ["new", "--session", "mine", "--gpu", "T4", "--high-mem"] in fake.asked
    assert (fake.machines, fake.flushed) == ({}, ["mine"])


@pytest.mark.parametrize("ending", [signal.SIGINT, signal.SIGTERM, signal.SIGHUP])
def test_the_machine_stops_when_the_command_is_ended(fake, folder, write, ending):
    script = write("import time; print('up'); time.sleep(60)")
    command = [sys.executable, "-m", "colab_jobs", "run", "--every", "1", str(script)]
    out, err = folder / "out", folder / "err"
    with out.open("wb") as stdout, err.open("wb") as stderr:
        process = subprocess.Popen(command, stdout=stdout, stderr=stderr)
    end = time.monotonic() + 20
    while out.read_text() != "up\n" and time.monotonic() < end:
        time.sleep(0.05)
    process.send_signal(ending)
    assert process.wait(20) == (130 if ending == signal.SIGINT else 128 + ending)
    assert "Traceback" not in err.read_text()
    assert fake.machines == {}


def test_a_kept_machine_can_be_stopped(fake, folder, write, capfd):
    script = str(write("print(1)"))
    assert main(["run", "--name", "mine", "--keep", "--every", "1", script]) == 0
    assert list(fake.machines) == ["mine"]
    assert main(["stop", "mine"]) == 0
    assert fake.machines == {}
    assert main(["stop", "mine"]) == 1
    assert capfd.readouterr().err.endswith("colab-jobs: no machine called mine is running\n")


def test_sign_in_hands_the_terminal_to_googles_command(monkeypatch):
    monkeypatch.setenv("COLAB_JOBS_COMMAND", "sh -c 'exit 5'")
    assert main(["sign-in"]) == 5


def test_it_says_its_version():
    done = subprocess.run(
        [Path(sys.executable).with_name("colab-jobs"), "--version"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert done.stdout == "0.1.0\n"


@pytest.mark.parametrize(
    ("options", "says"),
    [
        (["--fetch", "a/m.pt", "--fetch", "b/m.pt"], "--fetch: two would be called m.pt"),
        (["--send", "x/a", "--send", "a"], "--send: two would be called a,"),
        (["--send", "x/job.py"], "--send: two would be called job.py"),
        (["--fetch", "m", "--into", "job.py"], "--into: nothing can be written to"),
        (["--fetch", ".."], "'..' is not the name of a file"),
        (["--drive", ""], "'' is not the name of a file or folder"),
        (["--keep", "--backend", "local"], "--keep: the local backend ends"),
        (["--every", "abc"], "give a number of seconds, 600 at most"),
    ],
)
def test_what_would_lose_files_is_refused_first(fake, folder, write, capfd, options, says):
    write("")
    (folder / "x").mkdir()
    write("", "x/job.py")
    write("", "x/a")
    write("", "a")
    with pytest.raises(SystemExit) as stopped:
        main(["run", *options, "job.py"])
    assert stopped.value.code == 2
    assert says in capfd.readouterr().err
    assert fake.asked == []


def test_one_file_that_cannot_be_saved_does_not_cost_the_others(folder, write, capfd):
    write("open('a', 'w').close(); open('b', 'w').close()")
    (folder / "a/a").mkdir(parents=True)
    assert main(["run", "--backend", "local", "--fetch", "a", "--fetch", "b", "job.py"]) == 1
    assert (folder / "b").is_file()
    assert "Traceback" not in capfd.readouterr().err


def _is_there(number):
    return not subprocess.run(["ps", "-p", number], capture_output=True).returncode


@pytest.mark.parametrize("ending", [signal.SIGTERM, signal.SIGINT])
def test_a_local_script_ends_with_the_command(folder, write, ending):
    write("import os, time; print(os.getpid()); time.sleep(60)")
    command = [sys.executable, "-m", "colab_jobs", "run", "--backend", "local", "--every", "1"]
    with subprocess.Popen([*command, "job.py"], stdout=subprocess.PIPE, text=True) as running:
        assert running.stdout
        script = running.stdout.readline().strip()
        assert _is_there(script)
        running.send_signal(ending)
        assert running.wait(30) == (130 if ending == signal.SIGINT else 128 + ending)
    end = time.monotonic() + 5  # the system takes a moment to clear away what has ended
    while _is_there(script):
        assert time.monotonic() < end
        time.sleep(0.05)


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write everywhere")
def test_a_folder_that_takes_no_files_is_refused_first(folder, write, capfd):
    write("")
    (folder / "shut").mkdir(0o500)
    with pytest.raises(SystemExit):
        main(["run", "--fetch", "a", "--into", "shut/new", "job.py"])
    assert "nothing can be written to" in capfd.readouterr().err


def test_nohup_is_respected(monkeypatch):
    was = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        assert main(["stop", "--backend", "local", "none"]) == 1
        assert signal.getsignal(signal.SIGHUP) is signal.SIG_IGN
    finally:
        signal.signal(signal.SIGHUP, was)


def test_a_reader_that_has_enough(folder, write):
    write("for n in range(50000): print(n)")
    command = f"'{sys.executable}' -m colab_jobs run --backend local --every 1 job.py | head -1"
    done = subprocess.run(["sh", "-c", command], capture_output=True, text=True)
    assert done.stdout == "0\n"
    assert "Error" not in done.stderr
