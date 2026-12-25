"""How Google's command is used."""

import shlex
import sys

import pytest

from colab_jobs import ColabJobsError, ConnectionLost, Hardware, colab
from colab_jobs.colab import COMMAND, Colab


def test_the_machine_is_asked_for_as_it_was_described(fake):
    Colab("one").start(Hardware("A100", "v5e1", high_mem=True))
    assert fake.asked[-1] == [
        *("new", "--session", "one"),
        *("--gpu", "A100", "--tpu", "v5e1", "--high-mem"),
    ]


def test_what_google_says_reaches_the_user(fake):
    with pytest.raises(ConnectionLost) as error:
        Colab("one").start(Hardware("K80"))
    assert str(error.value) == (
        "colab new failed: Invalid value for --gpu: unsupported value 'K80'. Supported: T4, A100."
    )


def test_a_machine_is_known_by_its_whole_name(fake):
    Colab("one-two").start(Hardware())
    assert not Colab("one").running()
    assert not Colab("two").running()


def test_a_user_who_is_not_signed_in_is_told_how(fake):
    fake.losses = ["before"]
    with pytest.raises(ColabJobsError, match=r"have not signed in .* run: colab-jobs sign-in"):
        Colab("one").start(Hardware())


def test_what_the_code_prints_cannot_be_taken_for_its_end(fake):
    machine = Colab("one")
    machine.start(Hardware())
    code = f"print({colab.END!r}); print({colab.BEGIN!r}); print('x', end='')"
    assert machine.execute(code, 10) == f"{colab.END}\n{colab.BEGIN}\nx"


def test_a_command_that_hangs_is_a_lost_connection(monkeypatch):
    monkeypatch.setenv(COMMAND, f"'{sys.executable}' -c 'import time; time.sleep(60)'")
    with pytest.raises(ConnectionLost, match=r"colab sessions took more than 0\.3 seconds"):
        Colab("one")._run("sessions", limit=0.3)


def test_an_answer_that_breaks_off_is_a_lost_connection(monkeypatch, tmp_path):
    said = f"{colab.BEGIN}\nhalf of what the code prints"
    (tmp_path / "colab.py").write_text(f"print({said!r})")
    monkeypatch.setenv(COMMAND, shlex.join([sys.executable, str(tmp_path / "colab.py")]))
    with pytest.raises(ConnectionLost, match="did not answer: half of what the code prints"):
        Colab("one").execute("print('x')", 10)


def test_a_command_that_is_not_there_is_named(monkeypatch):
    monkeypatch.setenv(COMMAND, "/no/such/colab --auth adc")
    with pytest.raises(ColabJobsError, match=r"Google's command does not start: .*no/such/colab"):
        Colab("one").running()


def test_the_command_that_came_with_us_is_used(monkeypatch):
    monkeypatch.delenv(COMMAND, raising=False)
    assert colab.command() == [str(colab.Path(sys.executable).with_name("colab"))]
    monkeypatch.setattr(sys, "executable", "/no/such/python")
    assert colab.command() == ["colab"]


def test_drive_waits_until_the_user_has_allowed_it(fake, caplog):
    machine = Colab("one")
    machine.start(Hardware())
    fake.refusals = 2
    assert machine.mount_drive() == "/content/drive/MyDrive"
    assert machine.mount_drive() == "/content/drive/MyDrive"
    assert fake.browsers[1:] == ["true", "true"]  # only the first try opens a page
    said = "allow the machine to use your Google Drive on this page: https://accounts.example/ok"
    assert [record.getMessage() for record in caplog.records] == [said]


def test_drive_that_nobody_allows_is_given_up(fake, monkeypatch):
    machine = Colab("one")
    machine.start(Hardware())
    fake.refusals = 1000
    monkeypatch.setattr(colab, "CONSENT", 0.5)
    with pytest.raises(ColabJobsError, match="nobody allowed it on the page that Google opened"):
        machine.mount_drive()
