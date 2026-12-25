"""What runs on the machine. The file is sent there, so it needs nothing but Python itself.

A call whose answer is lost is made again. So each function here can be called twice with the same
arguments, and the second call changes nothing. Arguments and answers travel as JSON.
"""

import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import zipfile
from collections.abc import Callable, Collection
from pathlib import Path

# Runs a command with its output in a file, then writes its exit code to another file in one step.
RUN = 'job=$1; shift; "$@" > "$job/log" 2>&1; echo $? > "$job/code"; mv "$job/code" "$job/exit"'
KILLED = -1
MOST = 65536


def prepare(folder: str) -> None:
    """Make a folder."""
    Path(folder).mkdir(parents=True, exist_ok=True)


def digest(path: str | Path) -> str:
    """The SHA-256 of a file."""
    with Path(path).open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def receive(parcel: str, target: str, expected: str, is_folder: bool) -> None:
    """Put a file that has arrived where it belongs. A folder arrives as a zip."""
    arrived, receipt, place = Path(parcel), Path(parcel + ".received"), Path(target)
    if receipt.exists():
        return
    if digest(arrived) != expected:
        raise OSError(f"{place.name} arrived damaged")
    if is_folder:
        place.mkdir(parents=True, exist_ok=True)
        unpack(arrived, place)
    else:
        place.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(arrived, place)
    receipt.touch()
    arrived.unlink()


def pack(folder: Path, archive: Path, leave_out: Collection[str] = ()) -> dict:
    """Put a folder into a zip. Return what is not in it, with the reasons.

    Links are followed as long as they stay in the folder. One that leads out of it could bring
    along what nobody meant to send.
    """
    left_out, home = {}, folder.resolve()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False) as packed:
        for place, folders, files in folder.walk(follow_symlinks=True, on_error=_raise):
            packed.write(place, place.relative_to(folder))
            folders[:] = sorted(set(folders) - set(leave_out))
            for path in [place / name for name in (*folders, *sorted(files))]:
                if reason := _why_not(path, home):
                    left_out[str(path)] = reason
                elif path.is_file():
                    packed.write(path, path.relative_to(folder))
            folders[:] = [name for name in folders if str(place / name) not in left_out]
    return left_out


def _why_not(path: Path, home: Path) -> str | None:
    """Why something does not go into the zip, if it does not."""
    if not (path.is_file() or path.is_dir()):
        return "it is no file, or a link to nowhere"
    real = path.resolve()
    if not real.is_relative_to(home):
        return "it is a link that leads out of the folder"
    if path.is_dir() and path.parent.resolve().is_relative_to(real):
        return "it leads back to a folder that it is in"
    return None


def _raise(error: OSError) -> None:
    raise error


def unpack(archive: Path, folder: Path) -> None:
    """Take a folder out of a zip. Programs in it can still be run."""
    with zipfile.ZipFile(archive) as packed:
        for one in packed.infolist():
            path = Path(packed.extract(one, folder))
            if not one.is_dir() and one.external_attr >> 16 & 0o111:
                path.chmod(path.stat().st_mode | 0o111)


def hand_over(source: str, parcel: str) -> dict:
    """Make a copy to fetch and describe it, or list what is there in its place."""
    wanted = Path(source)
    left_out = {}
    if wanted.is_dir():
        left_out = pack(wanted, Path(parcel))
    elif wanted.exists():
        shutil.copyfile(wanted, parcel)
    else:
        beside = wanted.parent.iterdir() if wanted.parent.is_dir() else ()
        return {"instead": sorted(path.name for path in beside)}
    return {"digest": digest(parcel), "is_folder": wanted.is_dir(), "left_out": left_out}


def forget(parcel: str) -> None:
    """Delete a copy that was fetched."""
    Path(parcel).unlink(missing_ok=True)


def start(place: str) -> None:
    """Start the script that the order in the job's folder describes, as a process of its own."""
    job = Path(place)
    if (job / "pid").exists():
        return
    order = json.loads((job / "order.json").read_text("utf-8"))
    (job / "order.json").unlink()  # it can hold passwords
    (job / "log").touch()
    process = subprocess.Popen(
        ["sh", "-c", RUN, "sh", place, sys.executable, *order["command"]],
        cwd=order["folder"],
        env={**os.environ, "PYTHONUNBUFFERED": "1", **order["env"]},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    (job / "pid").write_text(str(process.pid))
    process.returncode = 0  # tells Popen to let go of it: _is_alive() waits for it, not Popen


def look(place: str, offset: int, wait: float) -> dict:
    """Wait up to `wait` seconds for the script to end. Return what it wrote since `offset`."""
    job, end = Path(place), time.monotonic() + wait
    log = job / "log"
    code = _exit_code(job)
    while code is None and time.monotonic() < end and log.stat().st_size - offset < MOST:
        time.sleep(0.2)
        code = _exit_code(job)
    with log.open("rb") as file:
        file.seek(offset)
        text = file.read(MOST)
        is_all = not file.read(1)
    if code is None or not is_all:
        text = _whole_lines(text)
    return {
        "text": text.decode("utf-8", "replace"),
        "offset": offset + len(text),
        "exit": code if is_all else None,
    }


def stop(place: str, grace: float) -> int | None:
    """End the script and all that it started: ask first, and use force after `grace` seconds.

    Returns the exit code, which is KILLED unless the script had ended before.
    """
    job = Path(place)
    if (code := _exit_code(job)) is not None:
        return code
    group = int((job / "pid").read_text())
    for number in (signal.SIGTERM, signal.SIGKILL):
        end = time.monotonic() + grace
        while _signal(os.killpg, group, number) and time.monotonic() < end:
            number = 0  # from now on this only asks whether anybody is left
            _is_alive(group)
            time.sleep(0.05)
    return _exit_code(job)


def _exit_code(job: Path) -> int | None:
    """The script's exit code: None while it runs, KILLED when it ended without giving one."""
    alive = _is_alive(int((job / "pid").read_text()))
    if not (job / "exit").exists():
        if alive:
            return None
        (job / "exit").write_text(str(KILLED))
    return int((job / "exit").read_text())


def _is_alive(pid: int) -> bool:
    try:
        if os.waitpid(pid, os.WNOHANG)[0]:
            return False
    except ChildProcessError:  # it was started before the notebook's Python was, or it has ended
        pass
    return _signal(os.kill, pid, 0)


def _signal(send: Callable[[int, int], None], receiver: int, number: int) -> bool:
    """Send a signal, and say whether anybody was there to get it."""
    try:
        send(receiver, number)
    except (ProcessLookupError, PermissionError):  # macOS says "permission" when it has ended
        return False
    return True


def _whole_lines(text: bytes) -> bytes:
    r"""The text without a last line that is still being written. A \r ends a line too."""
    end = max(text.rfind(b"\n"), text.rfind(b"\r")) + 1
    return text[:end] if end or len(text) < MOST else text
