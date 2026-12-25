# Adding to colab-jobs

There are two things to plug in: where the machines come from, and where the files are kept. What
comes with colab-jobs is plugged in the same way.

## A backend: machines from somewhere else

A backend is a class with six methods. The contract is in
[`backend.py`](../src/colab_jobs/backend.py), and this is a whole one, for a computer that you reach
with `ssh`:

```python
"""Run jobs on a computer that ssh can reach. The machine's name is the host's name."""

import json
import shlex
import subprocess

from colab_jobs import Backend, CodeFailed, ConnectionLost

FRAME = """\
import json, traceback
try:
    exec({code!r}, {{}})
except BaseException as error:
    print("\\n" + json.dumps([f"{{type(error).__name__}}: {{error}}", traceback.format_exc()]))
else:
    print("\\nnull")
"""


class Ssh(Backend):
    home = "/tmp/colab-jobs"

    def start(self, hardware):
        self.ssh("mkdir", "-p", self.home)

    def running(self):
        return self.ssh("test", "-d", self.home, check=False).returncode == 0

    def stop(self):
        self.ssh("rm", "-rf", self.home)

    def execute(self, code, limit):
        frame = FRAME.format(code=code).encode()
        printed = self.ssh("python3", "-", given=frame, limit=limit).stdout.decode()
        printed, _, error = printed.rstrip("\n").rpartition("\n")
        if wrong := json.loads(error):
            raise CodeFailed(*wrong)
        return printed

    def upload(self, source, target):
        self.ssh("sh", "-c", 'cat > "$1"', "sh", target, given=source.read_bytes())

    def download(self, source, target):
        target.write_bytes(self.ssh("cat", source).stdout)

    def ssh(self, *command, given=b"", limit=600, check=True):
        try:
            return subprocess.run(
                ["ssh", self.name, shlex.join(command)],
                input=given,
                capture_output=True,
                timeout=limit,
                check=check,
            )
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
            raise ConnectionLost(f"{self.name} did not answer: {error}") from error
```

Use it from Python by giving the class to a machine:

```python
with Machine("my-server", backend=Ssh) as machine:
    machine.run("train.py")
```

For `colab-jobs run --backend ssh`, name it in the `pyproject.toml` of your package, and install that
package beside colab-jobs with `uv tool install ./colab-jobs --with ./your-package`, where both are
folders on your computer:

```toml
[project]
name = "your-package"
version = "0.1.0"
dependencies = ["colab-jobs"]

[project.entry-points."colab_jobs.backends"]
ssh = "your_package:Ssh"

[build-system]
requires = ["uv_build>=0.12,<0.13"]
build-backend = "uv_build"
```

The class goes into `src/your_package/__init__.py`.

What to keep in mind:

- Raise `ConnectionLost` when the machine did not answer, and only then. The call is made again.
- Raise `CodeFailed` when the code ran and failed.
- `home` is a folder that belongs to colab-jobs alone.
- `install()` works as it is when `pip` or `uv` is on the machine. `mount_drive()` and `release_drive()` are only
  for machines that can have a Google Drive.

Then add your class to `BACKENDS` in [`tests/test_backends.py`](../tests/test_backends.py). The tests in it
hold every backend to the same contract.

## A storage: files kept somewhere else

A storage says which folder on the machine a job's files are in. It has two methods, and this one
puts a bucket of Google Cloud Storage in that place:

```python
class Bucket:
    def __init__(self, name):
        self.name = name

    def open(self, backend):
        folder = f"{backend.home}/{self.name}"
        backend.execute(
            f"import os, subprocess\n"
            f"os.makedirs({folder!r}, exist_ok=True)\n"
            f"subprocess.run(['gcsfuse', {self.name!r}, {folder!r}], check=True)",
            limit=120,
        )
        return folder

    def close(self, backend):
        folder = f"{backend.home}/{self.name}"
        backend.execute(f"import subprocess; subprocess.run(['umount', {folder!r}])", limit=600)
```

```python
with Machine(storage=Bucket("my-bucket")) as machine:
    machine.run("train.py")
```

When a connection is lost, `open()` and `close()` are called again. So both must be safe to do twice.

## Something that runs on the machine

Put a function in [`remote.py`](../src/colab_jobs/remote.py) and call it with `Machine.ask("its_name", ...)`. It
uses only Python's standard library, takes and returns what JSON can hold, and must be safe to call
twice with the same arguments.
