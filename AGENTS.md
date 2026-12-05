# Repository Guidelines

## Project Structure

The Python package lives in `src/dual_run/`. The installed `dual-run` command and `python -m dual_run` both call `cli.main()`. Edit `cli.py` for argument parsing, partition selection, and launch orchestration.

- `storage.py` opens source partitions and prepares the private guest disk.
- `handoff.py` manages exclusive access to a writable NTFS data volume.
- `session.py` handles background boot and guest shutdown.
- `gpu.py` validates PCI devices and builds QEMU arguments for VFIO passthrough.

The README documents host dependencies and supported disk layouts. VM images and firmware are external to the repository.

## Development Commands

Run these from the repository root on Linux with Python 3.10 or newer.

- `pipx install .` builds and installs the CLI in an isolated environment.
- `PYTHONPATH=src /usr/bin/python3 -m dual_run launch --help` checks the launch options directly from the checkout.
- `PYTHONPATH=src /usr/bin/python3 -m dual_run list` exercises partition discovery without starting a guest.

## Coding Style

Use four-space indentation, `snake_case` for functions and variables, and uppercase names for module constants. Follow existing relative imports between package modules. Use context managers for file descriptors, temporary directories, and volume handoff so resources are released on failure. The project has no configured formatter or linter.

## Testing

There is no automated test suite or coverage threshold. Run `python3 -m compileall -q src` for a syntax check, then exercise the affected CLI command. For handoff changes, use a disposable NTFS volume because guest writes persist. Verify that a clean shutdown restores a previously mounted volume and an unconfirmed shutdown leaves it offline. Keep the Windows and EFI source partitions read-only.

## Commits and Pull Requests

Use short imperative commit subjects, as in `Initialize portable dual-run CLI`. In a pull request, describe the user-visible change and list the commands or hardware scenarios you tested. For disk or GPU changes, identify the disk layout or PCI configuration and flag any behavior that still needs hardware validation.
