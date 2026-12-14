# Docker UI

A native GNOME application (GTK 4 / Libadwaita) to manage Docker and Podman on Linux, rootless and rootful, in a single interface.

- Connections to the local daemons, or to remote ones over SSH or TCP with TLS
- Registries, images, containers, volumes, networks and system usage of the selected connection
- A top bar icon that keeps long operations running after the window is closed

The full specification is in [REQUIREMENTS.md](REQUIREMENTS.md) (Vietnamese); the implementation stages and what was verified in each are in [docs/ROADMAP.md](docs/ROADMAP.md).

## Status

Version 0.1.0 is feature-complete against the specification but **not yet released**. It has been exercised against rootful Docker 29 and rootless Podman 5.7 on Ubuntu 26.04. Rootful Podman, rootless Docker, remote daemons and the arm64 build have not been run against real systems.

## Install

A release attaches one executable per architecture, `docker-ui-linux-amd64` and `docker-ui-linux-arm64`. There is nothing to install:

```bash
chmod +x docker-ui-linux-amd64
./docker-ui-linux-amd64
```

It needs:

- a GNOME desktop on a distribution at least as new as Ubuntu 24.04 (the build machine);
- Docker or Podman, and permission to use its socket;
- for the top bar icon, the GNOME Shell extension [AppIndicator and KStatusNotifierItem Support](https://extensions.gnome.org/extension/615/appindicator-support/). Without it, closing the window quits;
- `ssh` for `ssh://` connections, with the host key already trusted and, for a key with a passphrase, the key loaded in the SSH agent;
- a Secret Service (GNOME Keyring) to store registry passwords.

## Keyboard shortcuts

| Keys | Action |
|---|---|
| Alt+1 … Alt+6 | Switch tab |
| Ctrl+N | Create, add or pull on the current tab |
| Enter | Submit a form |
| Ctrl+, | Preferences |
| Ctrl+W | Close the window |
| Ctrl+Q | Quit |

The shortcuts are off while a container terminal has the focus, so the shell receives those keys.

## Files

| Path | Content |
|---|---|
| `$XDG_CONFIG_HOME/docker-ui/` | connections, registries (without passwords) and settings |
| `$XDG_STATE_HOME/docker-ui/docker-ui.log` | log, rotated at 5 MiB with three old files |
| `$XDG_CONFIG_HOME/autostart/docker-ui.desktop` | present while "Start at Login" is on |

`$XDG_CONFIG_HOME` defaults to `~/.config`, `$XDG_STATE_HOME` to `~/.local/state`.

## Known limitations

- An image cannot be copied straight from one daemon to another; it is saved and loaded through this computer.
- Podman connections over TCP with TLS are not supported; use `ssh://`.
- Stopping a Podman runtime stops its API service only; running containers keep running.
- On Ubuntu 26.04, AppArmor can block rootless Podman from ending its `pasta` network process. Stopping the last container of a user-defined network then reports a permission error, although the container does stop. The `podman` command line does the same.
- Exporting and importing a Podman volume needs Podman 5.6 or newer (Ubuntu 24.04 packages 4.9).
- Starting or stopping a system-wide runtime asks for authorization through Polkit; that does not grant access to a socket only root may open.

## Development

Python 3.13 or newer and [uv](https://docs.astral.sh/uv/). Linting, type checking and tests need no GTK:

```bash
uv sync --frozen --group dev
uv run ruff check .
uv run ruff format --check .
uv run pylint src/docker_ui tests
uv run mypy src tests
uv run python -m unittest discover -s tests -v
uv run pre-commit install                  # run the checks on each commit
```

To run the application from source, `PyGObject` and `pycairo` are built from source and need the system packages; on Ubuntu 24.04:

```bash
sudo apt install libgtk-4-dev libadwaita-1-dev gir1.2-adw-1 gir1.2-vte-3.91 \
    gir1.2-secret-1 gir1.2-girepository-3.0 libgirepository-2.0-dev libcairo2-dev
uv sync --frozen --group dev --group gui
uv run --group gui docker-ui
```

To build the single file, with the same packages installed:

```bash
uv run --no-sync pyinstaller --clean --noconfirm scripts/docker-ui.spec
dist/docker-ui --self-test
```

## Releasing

Pushing an annotated tag `vX.Y.Z` that points to a commit on `main` builds both architectures and publishes a GitHub Release:

```bash
git tag -a v0.1.0 -m "v0.1.0"
git push origin v0.1.0
```

## License

MIT.
