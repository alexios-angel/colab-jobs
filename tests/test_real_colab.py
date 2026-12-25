"""One job on a real machine from Google Colab. It costs a tiny part of a compute unit.

Sign in first with `colab-jobs sign-in`, then run: uv run pytest -m colab
"""

import time

import pytest

from colab_jobs import JobFailed, Machine
from colab_jobs.colab import Colab

pytestmark = pytest.mark.colab

SCRIPT = """
import os, sys, time
import iniconfig
import pkg.helper
print(pkg.helper.word, sys.argv[1:], os.environ["TOKEN"][::-1], iniconfig.__name__)
print(open("data.bin", "rb").read() == bytes(range(256)))
time.sleep(5)
os.makedirs("out/deep", exist_ok=True)
open("out/deep/größe.txt", "w").write("done")
print("grüße")
raise SystemExit(int(sys.argv[1]))
"""


def test_a_job_from_beginning_to_end(folder, write, monkeypatch):
    monkeypatch.setattr("colab_jobs.machine.PAUSE", 2.0)
    monkeypatch.setattr(Machine, "patience", 600)  # Google's command hangs now and then
    (folder / "pkg").mkdir()
    write("word = 'neighbour'", "pkg/helper.py")
    (folder / "data.bin").write_bytes(bytes(range(256)))
    script = write(SCRIPT)
    lines = []
    with Machine() as machine:
        machine.put("pkg")
        machine.put("data.bin")
        machine.install("iniconfig")
        machine.run(script, "0", "b c", env={"TOKEN": "terces"}, output=lines.append)
        machine.get("out", "back")
        with pytest.raises(JobFailed) as error:
            machine.run(script, "3", env={"TOKEN": "x"}, output=str)
        machine.execute("kept = 41")
        assert machine.execute("print(kept + 1)") == "42\n"
        begun = time.monotonic()
        machine.start(write("import time; time.sleep(600)")).stop()
        assert time.monotonic() - begun < 60
    assert lines == ["neighbour ['0', 'b c'] secret iniconfig", "True", "grüße"]
    assert (folder / "back/deep/größe.txt").read_text() == "done"
    assert error.value.exit_code == 3
    assert not Colab(machine.name).running()
