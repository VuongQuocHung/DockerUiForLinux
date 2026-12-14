# Docker UI

A native GNOME application (GTK 4 / Libadwaita) to manage Docker and Podman on Linux, rootless and rootful, in a single interface.

The full product and engineering specification lives in [REQUIREMENTS.md](REQUIREMENTS.md). The staged implementation plan lives in [docs/ROADMAP.md](docs/ROADMAP.md).

## Status

Early development. The project foundation (tooling, logging, settings) and the Docker/Podman runtime layer are in place; the GTK application shell and the resource modules (registry, image, container, volume, network, system) are not implemented yet — see the roadmap for the current stage.

## System requirements

- Linux, amd64 or arm64.
- Docker or Podman installed.
- A GNOME desktop with GTK 4, to run the GUI (not needed to run the test suite).
- The GNOME Shell extension [AppIndicator and KStatusNotifierItem Support](https://extensions.gnome.org/extension/615/appindicator-support/), enabled, to run the GUI.
- Python 3.13 or newer.
- [uv](https://docs.astral.sh/uv/), to manage the Python version, virtual environment and dependencies.

## Development setup

```bash
uv sync --frozen --group dev
```

This installs everything needed to lint, type-check and run the test suite — it does **not** need GTK.

To also run the GUI from source, additionally install the `gui` dependency group. `PyGObject` and `pycairo` build from source and need the matching system development packages; on Ubuntu 24.04:

```bash
sudo apt install libgtk-4-dev libadwaita-1-dev gir1.2-adw-1 gir1.2-vte-3.91 \
    gir1.2-secret-1 libgirepository-2.0-dev libcairo2-dev
uv sync --frozen --group dev --group gui
```

## Common tasks

```bash
uv run ruff check .                        # lint
uv run ruff format .                       # format
uv run pylint src/docker_ui tests          # lint (pylint)
uv run mypy src tests                      # type-check
uv run python -m unittest discover -s tests -v   # run the test suite
uv run docker-ui                           # run the app (python -m docker_ui works too)
```

`pre-commit` runs the same checks on each commit once installed:

```bash
uv run pre-commit install
```

## License

MIT.
