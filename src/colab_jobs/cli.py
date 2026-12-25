"""The colab-jobs command."""

import argparse
import contextlib
import logging
import os
import signal
import sys
from collections.abc import Sequence
from importlib.metadata import version
from pathlib import Path

from colab_jobs import backend, colab
from colab_jobs.errors import ColabJobsError
from colab_jobs.job import EVERY
from colab_jobs.machine import Machine, own_name
from colab_jobs.storage import Drive

NAME = "colab-jobs"
log = logging.getLogger("colab_jobs")

RUN = """\
Run a Python script on a Google Colab machine, show what it prints, and stop the machine.

  colab-jobs run --gpu T4 --send data.csv --fetch model.pt train.py --epochs 3

Options of colab-jobs come before the script. What follows the script is for the script.
It runs in one folder with the files that you send, so it finds them by their names.
"""


def main(arguments: Sequence[str] | None = None) -> int:
    """Run the command, and return its exit code."""
    parser = _parser()
    options = parser.parse_args(arguments)
    if options.do is _run and (wrong := _what_is_wrong(options)):
        parser.error(wrong)
    logging.basicConfig(format=f"{NAME}: %(message)s", force=True)
    log.setLevel(logging.INFO)
    for ending in (signal.SIGTERM, signal.SIGHUP):  # else the machine would go on running
        if signal.getsignal(ending) is not signal.SIG_IGN:  # nohup ignores one on purpose
            signal.signal(ending, _end)
    try:
        return options.do(options)
    except BrokenPipeError:  # whoever read our output has enough, as in `| head`
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 1
    except (ColabJobsError, OSError) as error:
        print(f"{NAME}: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


def _end(number: int, _: object) -> None:
    sys.exit(128 + number)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=NAME, description="Run long Python scripts on Google Colab machines."
    )
    parser.add_argument("--version", action="version", version=version(NAME))
    commands = parser.add_subparsers(required=True, metavar="COMMAND")
    run = commands.add_parser(
        "run",
        help="run a script on a machine",
        description=RUN,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    run.set_defaults(do=_run)
    _add_machine(run)
    _add_files(run)
    run.add_argument("script", type=_file, metavar="SCRIPT")
    run.add_argument("arguments", nargs=argparse.REMAINDER, metavar="ARGUMENTS")
    stop = commands.add_parser("stop", help="stop a machine that was kept")
    stop.set_defaults(do=_stop)
    stop.add_argument("name", metavar="NAME")
    _add_backend(stop)
    sign_in = commands.add_parser("sign-in", help="sign in to Google Colab, once")
    sign_in.set_defaults(do=lambda _: colab.sign_in())
    return parser


def _add_machine(run: argparse.ArgumentParser) -> None:
    group = run.add_argument_group("the machine")
    group.add_argument("--gpu", metavar="NAME", help="with this GPU, such as T4, L4 or A100")
    group.add_argument("--tpu", metavar="NAME", help="with this TPU, such as v5e1")
    group.add_argument("--high-mem", action="store_true", help="with more memory (paid plans)")
    group.add_argument(
        "--install",
        default=[],
        action="append",
        metavar="PACKAGE",
        help="add this package from PyPI; may be repeated",
    )
    group.add_argument("--name", help="use the machine of this name, or name the new one")
    group.add_argument("--keep", action="store_true", help="do not stop the machine at the end")
    _add_backend(group)


def _add_backend(group: argparse._ActionsContainer) -> None:
    group.add_argument(
        "--backend",
        default="colab",
        choices=backend.names(),
        help="who gives the machine: colab, or local to try the script on this computer first",
    )


def _add_files(run: argparse.ArgumentParser) -> None:
    group = run.add_argument_group("the files")
    group.add_argument(
        "--send",
        type=_path,
        default=[],
        action="append",
        metavar="PATH",
        help="send this file or folder first; may be repeated",
    )
    group.add_argument(
        "--fetch",
        type=_name,
        default=[],
        action="append",
        metavar="NAME",
        help="fetch this file or folder at the end, also when the script fails; may be repeated",
    )
    group.add_argument("--into", type=Path, default=Path(), metavar="FOLDER", help="fetch to here")
    group.add_argument(
        "--drive",
        type=_name,
        metavar="FOLDER",
        help="keep the files in this folder of your Google Drive",
    )
    group.add_argument(
        "--env",
        type=_variable,
        default=[],
        action="append",
        metavar="NAME[=VALUE]",
        help="set an environment variable; without a value, the one it has here; may be repeated",
    )
    group.add_argument(
        "--every",
        type=_seconds,
        default=EVERY,
        metavar="SECONDS",
        help="ask for new output this often (default: %(default)g)",
    )


def _what_is_wrong(options: argparse.Namespace) -> str | None:
    """What would lose files at the end of a run. It is found before a machine costs anything."""
    for option, paths in (
        ("--send", [*options.send, options.script]),
        ("--fetch", map(Path, options.fetch)),
    ):
        names = [own_name(path) for path in paths]
        if twice := {name for name in names if names.count(name) > 1}:
            return f"{option}: two would be called {min(twice)}, and one would replace the other"
    if options.keep and options.backend == "local":
        return "--keep: the local backend ends with this command"
    into = options.into.absolute()
    there = next(one for one in (into, *into.parents) if os.path.exists(one))
    if options.fetch and not (there.is_dir() and os.access(there, os.W_OK)):
        return f"--into: nothing can be written to {there}"
    return None


def _run(options: argparse.Namespace) -> int:
    with Machine(
        options.name,
        gpu=options.gpu,
        tpu=options.tpu,
        high_mem=options.high_mem,
        storage=Drive(options.drive) if options.drive else None,
        keep=options.keep,
        backend=options.backend,
    ) as machine:
        for path in options.send:
            log.info("sending %s", path)
            machine.put(path)
        machine.install(*options.install)
        job = machine.start(options.script, *options.arguments, env=dict(options.env))
        for line in job.follow(options.every):
            print(line, flush=True)
        missing = _fetch(machine, options.fetch, options.into)
        job.check()
        if missing:
            raise ColabJobsError("\n".join(missing))
    return 0


def _stop(options: argparse.Namespace) -> int:
    machine = backend.load(options.backend)(options.name)
    if not machine.running():
        raise ColabJobsError(f"no machine called {options.name} is running")
    machine.stop()
    log.info("stopped %s", options.name)
    return 0


def _fetch(machine: Machine, names: list[str], into: Path) -> list[str]:
    """Fetch what is there, and return what to say about the rest."""
    missing = []
    for name in names:
        try:
            log.info("fetched %s", machine.get(name, into / Path(name).name))
        except ColabJobsError as error:
            missing.append(str(error))
    return missing


def _name(text: str) -> str:
    if Path(text).name in ("", ".."):
        raise argparse.ArgumentTypeError(f"{text!r} is not the name of a file or folder")
    return text


def _path(text: str) -> Path:
    if not (os.path.isfile(text) or os.path.isdir(text)):
        raise argparse.ArgumentTypeError(f"no such file or folder: {text}")
    return Path(text)


def _file(text: str) -> Path:
    if not os.path.isfile(text):
        raise argparse.ArgumentTypeError(f"no such file: {text}")
    return Path(text)


def _variable(text: str) -> tuple[str, str]:
    name, equals, value = text.partition("=")
    if not equals and name not in os.environ:
        raise argparse.ArgumentTypeError(f"{name} has no value here: write {name}=VALUE")
    return name, value if equals else os.environ[name]


def _seconds(text: str) -> float:
    with contextlib.suppress(ValueError):
        if 0 < float(text) <= 600:
            return float(text)
    raise argparse.ArgumentTypeError("give a number of seconds, 600 at most")


if __name__ == "__main__":
    sys.exit(main())
