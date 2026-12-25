"""A machine that is there as long as a `with` block, and what can be done with it."""

import contextlib
import functools
import json
import logging
import math
import os
import secrets
import tempfile
import time
import zipfile
from collections.abc import Callable, Generator, Mapping
from pathlib import Path
from types import TracebackType
from typing import Any, Self, TypeVar

from colab_jobs import backend as backends
from colab_jobs import remote
from colab_jobs.errors import ColabJobsError, ConnectionLost, MachineGone
from colab_jobs.job import Job
from colab_jobs.storage import Disk, Storage

PAUSE = 2.0
STOP = "colab-jobs stop %s"
LEFT_OUT = {".git", ".venv", "__pycache__", "node_modules"}
ASK = """\
def _colab_jobs_ask(path, function, arguments):
    import json
    space = {{}}
    with open(path, encoding="utf-8") as file:
        exec(compile(file.read(), path, "exec"), space)
    print(json.dumps(space[function](*json.loads(arguments))))
_colab_jobs_ask({path!r}, {function!r}, {arguments!r})
"""

Result = TypeVar("Result")
log = logging.getLogger(__name__)


@contextlib.contextmanager
def _files_here(name: object) -> Generator[None]:
    """Say what is wrong with a file on this computer in one line."""
    try:
        yield
    except (OSError, UnicodeError, zipfile.BadZipFile) as error:
        raise ColabJobsError(f"{name}: {error}") from error


class Machine:
    """A machine at Google Colab, or wherever the backend gets one.

    with Machine(gpu="T4") as machine:
        machine.put("data.csv")
        machine.run("train.py", "--epochs", "3")
        machine.get("model.pt")
    """

    patience = 600.0
    """For how many seconds a lost connection is tried again."""

    def __init__(
        self,
        name: str | None = None,
        *,
        gpu: str | None = None,
        tpu: str | None = None,
        high_mem: bool = False,
        storage: Storage | None = None,
        keep: bool = False,
        backend: str | Callable[[str], backends.Backend] = "colab",
    ) -> None:
        """Describe the machine. It is asked for when the `with` block begins.

        A machine that is running under the name already is used as it is. With `keep`, it goes on
        running, and costing, when the block ends. A backend is a name, or a class of your own.
        """
        self.name = name or f"job-{secrets.token_hex(3)}"
        self.keep = keep
        self.folder = ""
        self._hardware = backends.Hardware(gpu, tpu, high_mem)
        self._storage = storage or Disk()
        make = backends.load(backend) if isinstance(backend, str) else backend
        self._backend = make(self.name)
        self._jobs: list[Job] = []
        self._own = ""
        self._until = math.inf

    def __enter__(self) -> Self:
        """Get the machine, and the storage on it."""
        log.info("getting the machine %s", self.name)
        try:
            self._backend.start(self._hardware)
        except BaseException:
            self._stop_unwanted()
            raise
        try:
            self._own = f"{self._backend.home}/.colab-jobs"
            self._send_helper()
            self.folder = self._again(lambda: self._storage.open(self._backend))
            self.ask("prepare", self.folder)
        except BaseException:
            self._leave()
            raise
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Stop what still runs, wait for the storage, and give the machine back."""
        self._leave(is_lost=isinstance(error, ConnectionLost))

    def _stop_unwanted(self) -> None:
        """Stop a machine that we were given while the user pressed Ctrl+C, or after an error."""
        with contextlib.suppress(ColabJobsError):
            if not self.keep and self._backend.running():
                self._stop()

    def _leave(self, is_lost: bool = False) -> None:
        """Put things in order and stop. A connection that was given up is not waited for again."""
        if self.keep:
            log.warning(
                "%s goes on running, and costing. To stop it: %s", self.name, STOP % self.name
            )
            return
        self._until = time.monotonic() + (0 if is_lost else self.patience)
        try:
            for job in self._jobs:
                job.stop()
            self._again(lambda: self._storage.close(self._backend))
        except ColabJobsError as error:
            log.warning("%s was not left in order: %s", self.name, error)
        finally:
            self._until = math.inf  # stopping has all the time again: it saves money
            self._stop()

    def _stop(self) -> None:
        try:
            self._again(self._backend.stop)
        except MachineGone as error:
            log.warning("%s", error)
            return
        except BaseException:
            log.error("%s may still be running, and costing. Try: %s", self.name, STOP % self.name)
            raise
        log.info("stopped %s", self.name)

    def put(self, path: str | Path, name: str | None = None) -> str:
        """Send a file or a folder, and return its path on the machine.

        It goes into the folder where scripts run, under its own name or the one given. Folders
        called .git, .venv, __pycache__ and node_modules inside a folder are left out.
        """
        source = Path(path)
        if not (os.path.isfile(source) or os.path.isdir(source)):
            raise ColabJobsError(f"no such file or folder: {source}")
        target = self._place(name or own_name(source))
        parcel = f"{self._own}/{secrets.token_hex(8)}"
        with _files_here(source), _packed(source) as packed:
            self._again(lambda: self._backend.upload(packed, parcel))
            digest = remote.digest(packed)
        self.ask("receive", parcel, target, digest, source.is_dir(), limit=600)
        return target

    def get(self, name: str, path: str | Path | None = None) -> Path:
        """Fetch a file or a folder, and return its path here.

        It goes into the current folder under its own name, or to the path given. A file that is
        there already is replaced once the new one has arrived whole. When a folder has the name
        of the file, the file goes into it.
        """
        if path is None and own_name(Path(name)) != Path(name).name:
            raise ColabJobsError(f"say where to put {name!r}: it has no name of its own")
        source, target = self._place(name.rstrip("/")), Path(path or Path(name).name)
        parcel = f"{self._own}/{secrets.token_hex(8)}"
        sent = self.ask("hand_over", source, parcel, limit=600)
        if "instead" in sent:
            there = ", ".join(sent["instead"]) or "nothing"
            raise ColabJobsError(f"there is no {name} on {self.name}: there is {there}")
        with _files_here(target):
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=target.parent, prefix=".colab-jobs-") as scratch:
                arrived = Path(scratch, "parcel")
                self._again(lambda: self._backend.download(parcel, arrived))
                if remote.digest(arrived) != sent["digest"]:
                    raise ColabJobsError(f"{name} arrived damaged: fetch it again")
                if sent["is_folder"]:
                    remote.unpack(arrived, target)
                else:
                    if target.is_dir():  # as cp does it
                        target /= Path(name).name
                    arrived.replace(target)
        _tell(sent["left_out"])
        self.ask("forget", parcel)
        return target

    def install(self, *packages: str) -> None:
        """Add packages from PyPI to the Python that runs the scripts."""
        if packages:
            self._again(lambda: self._backend.install(packages))

    def execute(self, code: str, limit: float = 60) -> str:
        """Run a few lines in the machine's notebook, and return what they printed.

        What one call defines, the next one can use. This is for questions that take seconds; long
        work is a job. When the connection is lost, the code may have run or not, so it is not run
        again: that is a ConnectionLost.
        """
        return self._backend.execute(code, limit)

    def start(
        self, script: str | Path, *arguments: str, env: Mapping[str, str] | None = None
    ) -> Job:
        """Send a Python script, start it, and return at once with the job.

        It runs in the machine's folder, so it finds what was sent there by name. The values in
        `env` are sent in a file that is deleted when the script starts.
        """
        place = self.put(script)
        job = Job(self, f"{self._own}/{secrets.token_hex(8)}", Path(script).name)
        order = {"command": [place, *arguments], "folder": self.folder, "env": dict(env or {})}
        self.ask("prepare", job.place)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8") as file:
            json.dump(order, file)
            file.flush()
            self._again(lambda: self._backend.upload(Path(file.name), f"{job.place}/order.json"))
        self.ask("start", job.place)
        self._jobs.append(job)
        log.info("%s runs on %s", job.name, self.name)
        return job

    def run(
        self,
        script: str | Path,
        *arguments: str,
        env: Mapping[str, str] | None = None,
        output: Callable[[str], object] = print,
    ) -> None:
        """Run a script to its end, and give each line it writes to `output`.

        A script that ends with an error is a JobFailed.
        """
        job = self.start(script, *arguments, env=env)
        for line in job.follow():
            output(line)
        job.check()

    def ask(self, function: str, *arguments: object, limit: float = 60) -> Any:
        """Call one of the functions of remote.py on the machine. For this package's own use."""
        code = ASK.format(path=self._helper, function=function, arguments=json.dumps(arguments))
        printed = self._again(lambda: self._backend.execute(code, limit))
        return json.loads(printed.splitlines()[-1])

    @functools.cached_property
    def _helper(self) -> str:
        return f"{self._own}/{remote.digest(remote.__file__)[:12]}.py"

    def _send_helper(self) -> None:
        make = f"import os; os.makedirs({self._own!r}, exist_ok=True)"
        self._again(lambda: self._backend.execute(make, 60))
        self._again(lambda: self._backend.upload(Path(remote.__file__), self._helper))

    def _place(self, name: str) -> str:
        return name if name.startswith("/") else f"{self.folder}/{name}"

    def _again(self, action: Callable[[], Result]) -> Result:
        """Do something until the machine answers, or for as long as our patience lasts."""
        end, pause = min(self._until, time.monotonic() + self.patience), PAUSE
        while True:
            try:
                return action()
            except ConnectionLost as lost:
                if self._is_gone():
                    raise MachineGone(
                        f"{self.name} is not listed any more. Colab ends a machine that is idle, "
                        "too old, or out of compute units. To be sure that it costs nothing, look "
                        "at the list of your machines there"
                    ) from lost
                if time.monotonic() + pause > end:
                    raise
                log.info("%s. Trying again in %g seconds", lost, pause)
            time.sleep(pause)
            pause = min(2 * pause, 30.0)

    def _is_gone(self) -> bool:
        with contextlib.suppress(ConnectionLost):
            return not self._backend.running()
        return False


def own_name(path: Path) -> str:
    """What a file or folder is called, also when it is given as `.` or `..`. Links keep theirs."""
    name = path.absolute().name
    return path.resolve().name if name == ".." else name


@contextlib.contextmanager
def _packed(source: Path) -> Generator[Path]:
    """The file itself, or a folder as a zip that is there as long as the block."""
    if source.is_file():
        yield source
        return
    with tempfile.TemporaryDirectory(prefix="colab-jobs-") as scratch:
        packed = Path(scratch, "folder.zip")
        _tell(remote.pack(source, packed, LEFT_OUT))
        yield packed


def _tell(left_out: Mapping[str, str]) -> None:
    for name, reason in left_out.items():
        log.warning("left out %s: %s", name, reason)
