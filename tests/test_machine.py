"""What a machine does with files, code and a bad connection."""

import json
import logging
import os
import random
import time
from pathlib import Path

import pytest

from colab_jobs import (
    CodeFailed,
    ColabJobsError,
    ConnectionLost,
    Drive,
    JobFailed,
    Machine,
    MachineGone,
)
from colab_jobs.colab import Colab

COUNT = "open('count', 'a').write('x')\nprint(len(open('count').read()))"


def test_a_folder_arrives_without_what_nobody_wants(machine, folder):
    for name in ("src/pkg/one.py", "src/.git/config", "src/pkg/__pycache__/x", "src/.env"):
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(name)
    (folder / "src/empty").mkdir()
    (folder / "src/nowhere").symlink_to("gone")
    os.utime(folder / "src/pkg/one.py", (0, 0))  # a zip knows no year before 1980
    assert machine.put("src", "code") == f"{machine.folder}/code"
    assert machine.get("code", "back/code") == folder.joinpath("back/code").relative_to(folder)
    found = {str(path.relative_to(folder / "back/code")) for path in folder.glob("back/code/**/*")}
    assert found == {"pkg", "pkg/one.py", ".env", "empty"}
    machine.get("code/")
    assert (folder / "code/pkg/one.py").read_text() == "src/pkg/one.py"


def test_a_file_goes_where_it_is_told(machine, folder):
    (folder / "a.txt").write_text("a")
    machine.put("a.txt", "deep/down/b.txt")
    assert machine.get("deep/down/b.txt") == folder.joinpath("b.txt").relative_to(folder)
    assert machine.put(folder / "." / "a.txt", "/" + machine.folder.strip("/") + "/c").endswith(
        "/c"
    )
    assert sorted(path.name for path in folder.iterdir()) == ["a.txt", "b.txt"]


def test_what_is_not_there_is_said(machine, folder):
    with pytest.raises(ColabJobsError, match=r"no such file or folder: no\.txt"):
        machine.put("no.txt")
    (folder / "a.txt").write_text("a")
    machine.put("a.txt")
    with pytest.raises(ColabJobsError, match=r"there is no b\.txt on test: there is a\.txt"):
        machine.get("b.txt")
    with pytest.raises(ColabJobsError, match="there is nothing"):
        machine.get("none/b.txt")


def test_a_damaged_file_does_not_replace_a_good_one(machine, folder, monkeypatch):
    (folder / "a.txt").write_text("good")
    machine.put("a.txt")
    monkeypatch.setattr(machine._backend, "download", lambda _, target: target.write_text("bad"))
    with pytest.raises(ColabJobsError, match="arrived damaged"):
        machine.get("a.txt")
    assert (folder / "a.txt").read_text() == "good"
    monkeypatch.setattr(
        machine._backend, "upload", lambda _, target: Path(target).write_text("bad")
    )
    with pytest.raises(CodeFailed, match=r"a\.txt arrived damaged"):
        machine.put("a.txt")


def test_code_keeps_what_earlier_code_defined(machine):
    machine.execute("model = 'loaded'")
    assert machine.execute("print(model)") == "loaded\n"


@pytest.mark.parametrize("loss", ["before", "after"])
def test_a_lost_connection_changes_nothing(fake, folder, write, loss):
    """Every other call to Google's command goes wrong, but the script runs once."""
    write("one", "data.txt")
    script = write(COUNT + "\nprint(open('data.txt').read())")
    heard = []
    with Machine("one", backend="colab") as machine:
        fake.losses = random.Random(3).choices(["", loss], k=300)
        machine.put("data.txt")
        machine.run(script, output=heard.append)
        machine.get("count")
    assert heard == ["1", "one"]
    assert (folder / "count").read_text() == "x"
    assert fake.machines == {}


def test_your_own_code_is_not_run_twice(fake):
    with Machine("one") as machine:
        fake.losses = ["after"]
        with pytest.raises(ConnectionLost, match="no message from the kernel"):
            machine.execute("print(1)")
        assert sum("print(1)" in code for code in fake.code) == 1


def test_it_gives_up_when_patience_is_over(fake, monkeypatch):
    monkeypatch.setattr(Machine, "patience", 0.5)
    begun = time.monotonic()
    with pytest.raises(ConnectionLost, match=r"Connection was lost\."), Machine("one") as machine:
        fake.losses = ["before"] * 100
        try:
            machine.ask("prepare", machine.folder)
        finally:
            fake.losses = []
    assert 0.3 < time.monotonic() - begun < 10


def test_a_machine_that_colab_ended_is_not_waited_for(fake, write):
    script = write("import time; time.sleep(60)")
    with Machine("one") as machine:
        job = machine.start(script)
        fake.machines.pop("one").stop()
        with pytest.raises(MachineGone, match="one is not listed any more"):
            list(job.follow())


def test_the_machine_stops_whatever_happens(fake, write):
    script = write("import time; time.sleep(60)")
    with pytest.raises(KeyboardInterrupt), Machine("one") as machine:
        machine.start(script)
        raise KeyboardInterrupt
    assert fake.machines == {}
    with pytest.raises(JobFailed), Machine("one") as machine:
        machine.run(write("1 / 0"), output=str)
    assert fake.machines == {}


def test_a_storage_that_fails_leaves_no_machine(fake):
    class Broken(Drive):
        def open(self, backend):
            raise ColabJobsError("no storage today")

    with (
        pytest.raises(ColabJobsError, match="no storage today"),
        Machine("one", storage=Broken("x")),
    ):
        pass
    assert fake.asked[-1][0] == "stop"
    assert fake.machines == {}


@pytest.mark.parametrize("keep", [False, True])
def test_a_machine_that_arrives_after_ctrl_c_is_stopped(fake, monkeypatch, keep):
    def given_and_interrupted(self, hardware):
        fake.do_new("--session", self.name, given="")
        raise KeyboardInterrupt

    monkeypatch.setattr(Colab, "start", given_and_interrupted)
    with pytest.raises(KeyboardInterrupt), Machine("one", keep=keep):
        pass
    assert list(fake.machines) == (["one"] if keep else [])


def test_a_connection_lost_at_the_very_end_loses_nothing(fake):
    with Machine("one", storage=Drive("x")):
        fake.losses = ["before", "", "before"]
    assert (fake.machines, fake.flushed) == ({}, ["one"])


def test_a_machine_that_cannot_be_stopped_is_reported(fake, monkeypatch, caplog):
    monkeypatch.setattr(Machine, "patience", 0.1)
    with pytest.raises(ConnectionLost), Machine("one"):
        fake.losses = ["before"] * 100
    assert "one may still be running, and costing. Try: colab-jobs stop one" in caplog.text


def test_a_kept_machine_is_used_again(fake, folder, write, caplog):
    script = write(COUNT)
    heard = []
    for _ in range(2):
        with Machine("one", keep=True) as machine:
            machine.run(script, output=heard.append)
    assert heard == ["1", "2"]
    assert sum(call[0] == "new" for call in fake.asked) == 1
    assert "one goes on running, and costing. To stop it: colab-jobs stop one" in caplog.text


def test_drive_is_waited_for_before_the_machine_stops(fake, folder, write):
    script = write("import os; print(os.getcwd()); open('made', 'w').close()")
    heard = []
    with Machine("one", storage=Drive("/my/project/")) as machine:
        machine.run(script, output=heard.append)
        assert machine.folder == "/content/drive/MyDrive/my/project"
        assert heard[0].endswith("/drive/MyDrive/my/project")
        assert machine.get("made").exists()
    assert fake.flushed == ["one"]


def test_passwords_are_not_in_the_code_that_is_run(fake, write):
    script = write("import os; print(os.environ['TOKEN'][::-1])")
    heard = []
    with Machine("one") as machine:
        machine.run(script, "an argument", env={"TOKEN": "terces"}, output=heard.append)
        assert "terces" not in "".join(fake.code) + json.dumps(fake.asked)
        search = "import subprocess; print(subprocess.getoutput('grep -rl terces .'))"
        assert machine.execute(search) == "\n"
    assert heard == ["secret"]


def test_a_machine_gets_a_name_of_its_own(caplog):
    caplog.set_level(logging.INFO)
    with Machine(backend="local", gpu="T4") as one, Machine(backend="local") as two:
        assert one.name != two.name
        assert one.folder != two.folder
    assert "this is a local try" in caplog.text


def test_every_name_in_a_folder_arrives(machine, folder):
    (folder / "sent/run").mkdir(parents=True)
    (folder / "sent/v1..v2.txt").write_text("both")
    (folder / "sent/run/tool").write_text("#!/bin/sh\necho it runs\n")
    (folder / "sent/run/tool").chmod(0o755)
    place = machine.put("sent")
    asked = (
        f"import subprocess; print(subprocess.check_output([{place!r} + '/run/tool'], text=True))"
    )
    assert machine.execute(asked).strip() == "it runs"
    machine.get("sent", "back")
    assert (folder / "back/v1..v2.txt").read_text() == "both"


def test_links_inside_a_folder_are_followed_and_others_named(machine, folder, caplog):
    (folder / "sent/data").mkdir(parents=True)
    (folder / "sent/data/v7.csv").write_text("7")
    (folder / "sent/latest").symlink_to("data")
    (folder / "sent/me").symlink_to(folder / "sent")
    (folder / "sent/nowhere").symlink_to("none")
    (folder / "secret").write_text("private")
    (folder / "sent/up").symlink_to("..")
    (folder / "sent/key").symlink_to("../secret")
    machine.put("sent")
    said = caplog.text
    machine.get("sent", "back")
    assert (folder / "back/latest/v7.csv").read_text() == "7"
    assert sorted(path.name for path in (folder / "back").iterdir()) == ["data", "latest"]
    assert "left out sent/me: it leads back" in said
    assert "left out sent/nowhere: it is no file" in said
    assert "left out sent/up: it is a link that leads out" in said
    assert "left out sent/key: it is a link that leads out" in said


def test_links_that_a_script_made_come_back(machine, folder, caplog):
    machine.execute(
        f"import os; os.makedirs({machine.folder!r} + '/out/run1'); os.chdir({machine.folder!r})\n"
        "open('out/run1/a', 'w').close(); os.symlink('run1', 'out/latest')\n"
        "os.symlink('/etc', 'out/etc')"
    )
    machine.get("out")
    assert (folder / "out/latest/a").exists()
    assert "/out/etc: it is a link that leads out" in caplog.text


def test_a_linked_file_has_the_name_of_the_link(machine, folder):
    (folder / "v7.csv").write_text("7")
    (folder / "data.csv").symlink_to("v7.csv")
    assert machine.put("data.csv").endswith("/data.csv")


def test_a_pipe_is_not_waited_for(machine, folder):
    (folder / "sent").mkdir()
    os.mkfifo(folder / "sent/pipe")
    machine.put("sent")
    with pytest.raises(ColabJobsError, match="no such file or folder"):
        machine.put("sent/pipe")


def test_trouble_with_files_here_is_said_in_one_line(machine, folder):
    (folder / "a").write_text("new")
    machine.put("a")
    (folder / "taken").mkdir()
    machine.get("a", "taken")
    assert (folder / "taken/a").read_text() == "new"
    (folder / "full/a").mkdir(parents=True)
    with pytest.raises(ColabJobsError, match=r"^full.*directory"):
        machine.get("a", "full")
    with pytest.raises(ColabJobsError, match=r"^a/b: "):
        machine.get("a", "a/b")
    with pytest.raises(ColabJobsError, match="say where to put"):
        machine.get("..")


def test_a_connection_that_was_given_up_is_not_waited_for_again(fake, folder, write, monkeypatch):
    monkeypatch.setattr(Machine, "patience", 3)
    with pytest.raises(ConnectionLost), Machine("one") as machine:
        machine.start(write("import time; time.sleep(60)"))
        fake.losses = ["before"] * 10_000
        began = time.monotonic()
        machine.ask("look", machine._jobs[0].place, 0, 0.1)
    assert time.monotonic() - began < 2.5 * 3  # asking, and stopping the machine
    fake.losses = []
