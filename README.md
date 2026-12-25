# colab-jobs

Run a long Python script on a Google Colab machine from your terminal, watch what it prints, and get
its files back. The machine is stopped at the end, also when the script fails.

```sh
colab-jobs run --gpu T4 --send data.csv --fetch model.pt train.py --epochs 3
```

```text
colab-jobs: getting the machine job-3fa2c1
colab-jobs: sending data.csv
colab-jobs: train.py runs on job-3fa2c1
epoch 1: loss 0.81
epoch 2: loss 0.44
epoch 3: loss 0.29
colab-jobs: fetched model.pt
colab-jobs: stopped job-3fa2c1
```

Try the same job on your own computer first. It takes the same steps, in a temporary folder, and
costs nothing:

```sh
colab-jobs run --backend local --send data.csv --fetch model.pt train.py --epochs 1
```

## When Google's own command is enough

Google has a command line for Colab, [google-colab-cli](https://github.com/googlecolab/google-colab-cli),
and colab-jobs uses it for everything it asks of Colab. For a short script, `colab run --gpu T4 train.py`
does the job. colab-jobs is for scripts that take hours, and for files:

| `colab run` | `colab-jobs run` |
| --- | --- |
| The script ends with the connection: when Wi-Fi drops, the machine is stopped and the work is lost | The script is a process of its own. A lost connection is tried again for ten minutes, and what the script wrote meanwhile is shown |
| Ends a script that prints nothing for 30 seconds, unless you say `--timeout 0` | A script can be silent for as long as it likes |
| You send and fetch files one by one, on a machine that you start and stop yourself | `--send` and `--fetch` take files and folders, and check that they arrived whole |
| You mount Google Drive yourself, and press Enter when you have allowed it | `--drive FOLDER` mounts it, sees by itself that you allowed it, and waits at the end until Drive has every file |

## Install

You need Linux, macOS or [WSL](https://learn.microsoft.com/windows/wsl/), Python 3.12 or newer and
[uv](https://docs.astral.sh/uv/). Download this repository, and in its folder run:

```sh
uv tool install .
colab-jobs sign-in
```

`sign-in` shows a Google page to open and asks for the code that it gives you. Google's command keeps
the sign-in in your computer's keyring. On a computer that has none, such as a server or WSL, it can
keep it in a plain file instead. Do that only where nobody else can read your files:

```sh
uv tool install . --with keyrings.alt
```

## The command

`colab-jobs run [OPTIONS] SCRIPT [ARGUMENTS]` runs a script. What follows the script is handed to it.

| Option | What it does |
| --- | --- |
| `--gpu NAME`, `--tpu NAME`, `--high-mem` | What the machine should have, such as `--gpu T4`. Which ones you get depends on your Colab plan. |
| `--send PATH` | Sends a file or a folder first. May be repeated. |
| `--fetch NAME`, `--into FOLDER` | Fetches a file or a folder at the end, also when the script failed. `--fetch` may be repeated. A file of that name is replaced. |
| `--install PACKAGE` | Adds a package from PyPI. May be repeated. |
| `--env NAME=VALUE` | Sets an environment variable. `--env NAME` takes the value it has on your computer, so that a password is not in your shell's history. |
| `--drive FOLDER` | Keeps the job's files in this folder of your Google Drive |
| `--name NAME`, `--keep` | `--keep` leaves the machine running, and `--name` uses it again. `colab-jobs stop NAME` stops it. |
| `--backend NAME` | `colab`, or `local` for a try on this computer |
| `--every SECONDS` | How often new output is fetched. 15 by default. |

The script runs in one folder with the files that you sent. So `open("data.csv")` and `import helper`
find them, and what the script writes there can be fetched by its name.

The exit code is 0 when all went well, 1 when the script or something else failed, and 2 when the
command was typed wrong.

## From Python

```python
from colab_jobs import Drive, JobFailed, Machine

with Machine(gpu="T4", storage=Drive("experiments/digits")) as machine:
    machine.install("lightning")
    machine.put("src/digits")
    machine.put("data.csv")
    try:
        machine.run("train.py", "--epochs", "3")
    except JobFailed as error:
        print(error, error.exit_code)
    machine.get("model.pt", "models/digits.pt")
```

`machine.start(...)` returns a job at once. `job.follow()` gives its lines, `job.stop()` ends it.
`machine.execute("...")` runs a few lines in the machine's notebook and returns what they printed.
Everything that can go wrong is a `ColabJobsError`. Progress goes to the logger `colab_jobs`.

## Good to know

- **It can cost money.** A GPU machine uses compute units for as long as it runs, not only while your
  script does. Stopping is tried for up to ten minutes as
  well. When it does not work, colab-jobs says so, and `colab-jobs stop NAME` tries
  again. `uvx --from google-colab-cli colab sessions` lists what is running.
- **Machines do not last.** Colab ends them after 12 hours at most, or 24 with Pro+, and it can end
  one earlier. Save your work as you go, with `--drive`.
- **Colab has rules.** Its [FAQ](https://research.google.com/colaboratory/faq.html) lists what
  machines may not be used for, and more for those without paid compute units. Using several accounts
  to get around a limit is never allowed. colab-jobs does not keep an idle machine alive.
- **Big files** go through memory, here and there. For more than a few hundred megabytes, put the data
  in Drive, or let the script download it.
- **Links in a folder** are followed when they lead to a place in the same folder. Others are left out,
  with a message, because they could bring along files that you did not mean to send.
- **Your terminal has to stay open.** Colab stops a machine that nobody asks anything.
- This project is not made or endorsed by Google.

## More

[docs/architecture.md](docs/architecture.md) says how it works, and
[docs/extending.md](docs/extending.md) how to run jobs on machines from somewhere else, or keep their
files somewhere else. [CONTRIBUTING.md](CONTRIBUTING.md) says how to change it.
