"""The documents say what is true."""

import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from documents import ROOT, blocks, example

from colab_jobs import Machine, backend, job
from colab_jobs.cli import main
from colab_jobs.local import Local

README = (ROOT / "README.md").read_text("utf-8")
PATIENCE, EVERY = Machine.patience, job.EVERY  # before a fixture makes them small


def test_the_first_example_works_as_shown(folder, write, monkeypatch):
    monkeypatch.setenv("PATH", str(Path(sys.executable).parent), prepend=":")
    write("1,2", "data.csv")
    write(
        "import sys\n"
        "for epoch, loss in enumerate([0.81, 0.44, 0.29][: int(sys.argv[2])], 1):\n"
        "    print(f'epoch {epoch}: loss {loss}')\n"
        "open('model.pt', 'w').close()\n",
        "train.py",
    )
    first, trial = blocks("README.md", "sh")[:2]
    command = first.replace("run --gpu T4", "run --backend local --every 1")
    done = subprocess.run(["bash", "-ec", command], capture_output=True, text=True, check=True)
    shown = blocks("README.md", "text")[0]
    lines = [re.sub("job-[0-9a-f]{6}", "job-3fa2c1", line) for line in done.stderr.splitlines()]
    assert lines == [line for line in shown.splitlines() if line.startswith("colab-jobs: ")]
    assert done.stdout.splitlines() == [li for li in shown.splitlines() if li.startswith("epoch")]
    subprocess.run(["bash", "-ec", trial], check=True, capture_output=True)


def test_the_python_example_works(folder, write, monkeypatch):
    (folder / "src/digits").mkdir(parents=True)
    write("", "src/digits/__init__.py")
    write("1,2", "data.csv")
    write("import digits; open('model.pt', 'w').close(); raise SystemExit(4)", "train.py")
    monkeypatch.setattr(backend, "load", lambda name: Local)
    monkeypatch.setattr(Local, "install", lambda self, packages: None)
    exec(blocks("README.md", "python")[0], {})
    assert (folder / "models/digits.pt").exists()


def test_every_option_has_a_row(capfd):
    with pytest.raises(SystemExit):
        main(["run", "--help"])
    options = set(re.findall(r"^  (?:-h, )?(--[a-z-]+)", capfd.readouterr().out, re.MULTILINE))
    table = " ".join(re.findall(r"^\| (`--.*?`) \|", README, re.MULTILINE))
    assert set(re.findall(r"--[a-z-]+", table)) == options - {"--help"}


def test_every_command_is_in_the_readme(capfd):
    with pytest.raises(SystemExit):
        main(["--help"])
    commands = re.findall(r"^    ([a-z-]+) ", capfd.readouterr().out, re.MULTILINE)
    assert sorted(commands) == ["run", "sign-in", "stop"]
    assert [one for one in commands if f"colab-jobs {one}" not in README] == []


def test_the_readme_gives_the_numbers_of_the_program():
    assert f"{PATIENCE / 60:g} minutes" in README.replace("ten minutes", "10 minutes")
    assert f"{EVERY:g} by default" in README


def test_the_entry_points_are_written_as_in_the_guide():
    group = tomllib.loads(blocks("docs/extending.md", "toml")[0])["project"]["entry-points"]
    assert list(group) == [backend.GROUP]


def test_a_storage_as_in_the_guide_is_used(folder, write, monkeypatch):
    """gcsfuse and umount are stand-ins that only say that they were called."""
    for name in ("gcsfuse", "umount"):
        tool = write(f'#!/bin/sh\necho {name} "$1" >> {folder}/called\n', name)
        tool.chmod(0o700)
    monkeypatch.setenv("PATH", str(folder), prepend=":")
    bucket = example("docs/extending.md", 2)["Bucket"]("my-bucket")
    with Machine(storage=bucket, backend="local") as running:
        running.run(write("open('made', 'w').close()"))
        assert running.folder.endswith("/my-bucket")
        place = running.folder
    assert (folder / "called").read_text() == f"gcsfuse my-bucket\numount {place}\n"
