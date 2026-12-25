# How colab-jobs is built

```text
cli.py        the command: reads the options, says what happens, picks the exit code
   |
machine.py    Machine: files to and fro, starting jobs, trying again, always stopping
   |     \
   |      job.py      Job: follows the output of one script, and how it ended
   |
   +---- storage.py   Disk, Drive: which folder on the machine the files are in
   |
backend.py    Backend: the contract for a machine, and finding a backend by its name
   |
   +---- colab.py     Colab: through `colab`, Google's own command
   +---- local.py     Local: this computer, to try a job (kernel.py is its notebook)

remote.py     runs on the machine: starts a script, reads its log, ends it
errors.py     what can go wrong
```

A file imports only what is below it. `backend.py` finds the backends by their entry points, so it
imports none of them. Everything a user may rely on is in `colab_jobs/__init__.py`.

## What happens in a run

1. The backend gets a machine, and the storage says which folder on it is ours.
2. `remote.py` is sent to the machine. From then on `Machine.ask("look", ...)` runs `look(...)` there and
   returns its answer. Arguments and answers are JSON.
3. A file is sent as a *parcel* under a random name, checked by its SHA-256, and only then put in its
   place. Fetching works the same way round.
4. A script is started as a process of its own. Its output goes to a file on the machine, and its exit
   code to another one.
5. `Job.follow()` asks for what is new in the output. The machine waits up to 15 seconds before it
   answers. Questions are asked only while a script runs; an idle machine is left to end.
6. At the end the machine stops: after success, an error, Ctrl+C, `kill` and a closed terminal.

## The rule that makes it hold

A connection can be lost before the machine has done something, or after it, and we cannot tell. So
**whatever is tried again must be safe to do twice.** Every function in `remote.py` is. A second
`start` finds the process number of the first and does nothing, and `look` says from which byte on it
wants the output.

What a user gives to `Machine.execute()` may not be safe to do twice, so it is never tried again.

## Why Google's command, and not its Python modules

The command is documented, and its options stay. The modules behind it change without notice. The
price is a second or two for each call, which does not matter to a job that takes hours.

That command ends with the same exit code when code fails and when the connection is lost. So
`colab.py` puts the code in a frame that prints a word at its beginning and at its end. No last word
means that the connection was lost.

## Secrets

Google's command also keeps what each call printed, in its own folder on your computer. So a script
that prints a password leaves it there.

The values of `--env` are sent in a file and not in code, because Google's command keeps a history of
the code that it runs. The script's start deletes that file on the machine.
