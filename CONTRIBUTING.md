# Contributing

You need [uv](https://docs.astral.sh/uv/) and git. Then:

```sh
uv sync
uv run pytest
```

Before you open a pull request, run what CI runs:

```sh
uv run ruff check
uv run ruff format --check
uv run ty check
uv run pytest
```

`uv run pytest -m colab` runs a small job on a real machine of yours at Colab. Sign in first.

[docs/architecture.md](docs/architecture.md) says how the parts fit, and
[docs/extending.md](docs/extending.md) shows how to add one.

## What a change needs

- **A test** that fails without it. It says what a user would see.
- **Small parts.** Ruff refuses a function that is too long or has too many branches. Split it, and
  give the parts names, instead of switching the rule off.
- **Types** on every function, and a docstring on everything public.
- **The documents**, when a command or an option changes. The tests run the examples in them.
- **A line in [CHANGELOG.md](CHANGELOG.md)**, when a user would notice it.

A new dependency has to earn its place: say in the pull request what it saves.
