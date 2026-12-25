"""A Google Colab on this computer, for the tests."""

import json
import socketserver
import sys
import threading
from pathlib import Path

import pytest

from colab_jobs import CodeFailed, Hardware, Machine
from colab_jobs.colab import COMMAND
from colab_jobs.local import Local

GOOGLE = """
import pathlib, sys, types
def flush_and_unmount():
    pathlib.Path({home!r}, "flushed").touch()
drive = types.SimpleNamespace(flush_and_unmount=flush_and_unmount)
sys.modules["google.colab"] = types.SimpleNamespace(drive=drive)
sys.modules["google"] = types.SimpleNamespace(colab=sys.modules["google.colab"])
"""
BOX = """\
Usage: colab new [OPTIONS]
Try 'colab new -h' for help.
╭─ Error ──────────────────────────────────────────────────────────────────╮
│ Invalid value for --gpu: unsupported value {gpu!r}. Supported: T4, A100. │
╰──────────────────────────────────────────────────────────────────────────╯
"""


class FakeColab:
    """Answers as Google's command line does, with temporary folders for machines."""

    def __init__(self):
        self.machines = {}
        self.asked = []  # the arguments of each call
        self.code = []  # the code of each exec
        self.losses = []  # what goes wrong with the calls to come: "before" or "after" the work
        self.refusals = 0  # how often the Drive is still refused
        self.browsers = []  # the BROWSER of each drivemount
        self.flushed = []  # the machines that waited for the Drive

    def answer(self, arguments, given="", browser=None):
        """Do what a call asks for. Return what it prints, and its exit code."""
        self.asked.append(arguments)
        loss = self.losses.pop(0) if self.losses else ""
        if loss == "before":
            return "", "RuntimeError: Connection was lost.\n", 1
        if arguments[0] == "drivemount":
            self.browsers.append(browser)
        done = getattr(self, "do_" + arguments[0])(*arguments[1:], given=given)
        return ("", "TimeoutError: no message from the kernel\n", 1) if loss else done

    def do_sessions(self, given):
        if not self.machines:
            return "[colab] No active sessions found on server.\n", "", 0
        lines = (f"[{name}] m-s-1abc | Hardware: T4 | Shape: Standard" for name in self.machines)
        return "\n".join(lines) + "\n", "", 0

    def do_new(self, _, name, *options, given):
        gpu = options[options.index("--gpu") + 1] if "--gpu" in options else None
        if gpu not in (None, "T4", "A100"):
            return "", BOX.format(gpu=gpu), 2
        machine = self.machines[name] = Local(name)
        machine.start(Hardware())
        machine.execute(GOOGLE.format(home=machine.home), 10)
        return f"[colab] Creating session '{name}'...\n[colab] Session READY.\n", "", 0

    def do_stop(self, _, name, given):
        if name not in self.machines:
            return "", f"[colab] Session '{name}' not found.\n", 1
        machine = self.machines.pop(name)
        if Path(machine.home, "flushed").exists():
            self.flushed.append(name)
        machine.stop()
        return "[colab] Session terminated.\n", "", 0

    def do_exec(self, _, name, __, limit, given):
        if name not in self.machines:
            return f"[colab] Session '{name}' not found.\n", "", 1
        machine = self.machines[name]
        self.code.append(given)
        try:
            printed = machine.execute(given.replace("/content", machine.home), float(limit))
        except CodeFailed as error:
            return "", error.traceback, 1
        return "[colab] A banner.\n" + printed.replace(machine.home, "/content"), "", 0

    def do_upload(self, _, name, source, target, given):
        home = self.machines[name].home
        done = self.copy("Upload", source, target.replace("/content", home))
        if target.endswith("/order.json"):  # it says where on the machine the script is
            order = Path(target.replace("/content", home))
            order.write_text(order.read_text().replace("/content", home))
        return done

    def do_download(self, _, name, source, target, given):
        return self.copy("Download", source.replace("/content", self.machines[name].home), target)

    def copy(self, what, source, target):
        try:
            Path(target).write_bytes(Path(source).read_bytes())
        except OSError as error:
            return f"[colab] {what} failed: {error}\n", "", 1
        return f"[colab] {what}ed\n", "", 0

    def do_drivemount(self, _, name, folder, given):
        page = "[colab] REQUIRED: Google Drive Authorization needed.\nhttps://accounts.example/ok\n"
        if self.refusals:
            self.refusals -= 1
            return page, "", 0
        Path(self.machines[name].home, "drive/MyDrive").mkdir(parents=True)
        return "Mounted at /content/drive\n", "", 0


@pytest.fixture
def fake(monkeypatch):
    """The stand-in for Google, in the place of Google's command."""
    colab = FakeColab()

    class Talk(socketserver.StreamRequestHandler):
        def handle(self):
            stdout, stderr, code = colab.answer(**json.loads(self.rfile.readline()))
            answer = {"stdout": stdout, "stderr": stderr, "code": code}
            self.wfile.write(json.dumps(answer).encode() + b"\n")

    with socketserver.TCPServer(("127.0.0.1", 0), Talk) as server:
        threading.Thread(target=server.serve_forever, args=(0.02,)).start()
        stand_in = Path(__file__).with_name("stand_in.py")
        monkeypatch.setenv(
            COMMAND, f"'{sys.executable}' -S '{stand_in}' {server.server_address[1]}"
        )
        yield colab
        server.shutdown()
    for machine in colab.machines.values():
        machine.stop()


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    """Do not wait long for anything."""
    monkeypatch.setattr(Machine, "patience", 8)
    monkeypatch.setattr("colab_jobs.machine.PAUSE", 0.01)
    monkeypatch.setattr("colab_jobs.colab.PAUSE", 0.01)
    monkeypatch.setattr("colab_jobs.job.EVERY", 0.5)


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """An empty current folder."""
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture
def machine():
    """A running machine on this computer."""
    with Machine("test", backend="local") as machine:
        yield machine


@pytest.fixture
def write(folder):
    """Writes a script into the current folder, and returns its path."""

    def write(code, name="job.py"):
        path = folder / name
        path.write_text(code, encoding="utf-8")
        return path

    return write
