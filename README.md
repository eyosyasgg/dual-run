# dual-run

A Linux CLI prototype for booting an existing Windows installation inside QEMU/KVM. The guest receives a disposable overlay, a private copy of the EFI partition, and a temporary virtual TPM. Closing the VM discards guest disk changes. Shut down from the Windows Start menu to finish a session.

## Install

Use Python 3.10 or newer. From the project directory, install the CLI with `pipx install .`. The host needs util-linux, QEMU system x86, qemu-img, OVMF, mtools, ntfs-3g, swtpm, and access to KVM. The optional host mount command uses UDisks2.

## Select and launch

1. Run `dual-run list` to see disks, partitions, filesystem types, labels, partition IDs, and mount points. NTFS data volumes appear as candidates because their filesystem type alone cannot identify Windows.
2. Use `dual-run launch` when there is one Windows candidate and one EFI candidate on its disk. With multiple candidates, use `dual-run launch --windows <windows-partition> --efi <efi-partition>`. Both selectors accept device paths or partition IDs from the listing.
3. Choose guest resources with `--cpus 2 --memory 4` (GiB). Use `--scratch <directory>` to place temporary files on a filesystem with space for the EFI copy and guest writes. The default uses Python's temporary directory, which can be RAM-backed.
4. To inspect a data partition separately on Linux, run `dual-run mount <partition>`. This requests a read-only host mount. To release it later, use `udisksctl unmount -b <device-path>`.

Launch opens the selected source partitions exclusively and read-only. It checks for the Windows SYSTEM hive, the Microsoft boot manager, and its BCD store. Where necessary, sudo opens the source handles. QEMU runs as the invoking user. If a source is already mounted, launch stops and leaves the mount in place.

## Background boot with a shared data volume

Use `dual-run launch --background --share-volume <volume-label>`. The selector also accepts a partition UUID or device path. Supply `--windows` and `--efi` if discovery is ambiguous. The selected data volume is excluded from Windows candidates. The launcher verifies the Windows hive before mounting the data volume.

This profile requests a cold boot and disables guest Hyper-V in the disposable BCD. It uses KVM, up to four lower-priority vCPUs, and 4–6 GiB of RAM by default. Temporary C: writes are capped at 2 GiB. Background scratch defaults to the user cache directory. Use Windows Shut down or press Ctrl+C once in the launcher to send the power button. A second Ctrl+C forces the guest off and can leave a partial install.

In Windows, open the **CONNECT** drive and run **Connect.cmd**. The **Files** share exposes the selected volume read-only. The **Games** share writes to its **GameInstalls** directory. The host owns the mounted volume throughout. Files written under Games persist. Windows registry entries and files written to C: disappear on exit. Installers that require a local target or substantial temporary space on C: may fail.

Sharing requires a writable native NTFS mount, a user namespace with subordinate UID/GID mappings, Samba server tools, smbclient, socat, bubblewrap with bind-fd support, and mformat. The background profile requires Python hivex bindings visible to the interpreter. When using distribution-provided bindings, run from the checkout with `PYTHONPATH=src /usr/bin/python3 -m dual_run` followed by the same arguments. An existing extracted runtime can be selected with `--runtime <runtime-usr-directory>` and, on Arch, `--samba-runtime <samba-usr-directory>`.

## Compatibility

The initial target is x86-64 Linux with KVM and a graphical QEMU backend, UEFI Windows on plain NTFS, and an EFI System Partition on the same GPT disk. This implementation handles either partition order and requires 512-byte logical sectors. Firmware discovery covers common distribution paths. Use `--ovmf-code` and `--ovmf-vars` together for another matching pair.

The portable launcher and its signed file shares are pending validation in a Windows guest. Encrypted Windows volumes and cross-disk boot layouts are outside the current implementation.
