# dual-run

A Linux CLI prototype for booting an existing Windows installation inside QEMU/KVM. The guest receives a disposable overlay, a private copy of the EFI partition, and a temporary virtual TPM. Windows system-disk writes are disposable. An explicitly attached data volume receives persistent writes. Shut down from the Windows Start menu to finish a session.

## Install

Use Python 3.10 or newer. From the project directory, install the CLI with `pipx install .`. The host needs util-linux, QEMU system x86, qemu-img, OVMF, mtools, ntfs-3g, swtpm, and access to KVM. The optional host mount command uses UDisks2.

## Select and launch

1. Run `dual-run list` to see disks, partitions, filesystem types, labels, partition IDs, and mount points. NTFS data volumes appear as candidates because their filesystem type alone cannot identify Windows.
2. Use `dual-run launch` when there is one Windows candidate and one EFI candidate on its disk. With multiple candidates, use `dual-run launch --windows <windows-partition> --efi <efi-partition>`. Both selectors accept device paths or partition IDs from the listing.
3. Choose guest resources with `--cpus 2 --memory 4` (GiB). Use `--scratch <directory>` to place temporary files on a filesystem with space for the EFI copy and guest writes. The default uses Python's temporary directory, which can be RAM-backed.
4. To inspect a data partition separately on Linux, run `dual-run mount <partition>`. This requests a read-only host mount. To release it later, use `udisksctl unmount -b <device-path>`.

Launch opens the selected source partitions exclusively and read-only. It checks for the Windows SYSTEM hive, the Microsoft boot manager, and its BCD store. Where necessary, sudo opens the source handles. QEMU runs as the invoking user. If a source is already mounted, launch stops and leaves the mount in place.

## Background boot with a local Windows data drive

From the checkout, use `./dual-run launch --attach-volume <volume-label>`. An attached volume selects the background compatibility profile automatically. The selector also accepts a partition UUID or device path. Close host applications and terminals using that volume first. Use a full Windows shutdown before switching between native Windows and the VM if Windows used the volume. Files on the attached volume, including deletions, are real and survive reboot.

The launcher verifies the boot inputs, unmounts the data partition normally through UDisks, checks NTFS write mountability, and acquires an exclusive writable descriptor. It presents the existing filesystem behind a second SATA disk with a temporary GPT. Windows assigns its drive letter. If Windows asks to initialize or format the disk, cancel and shut down. The Windows system partition and the physical EFI partition stay read-only. A game can save its files to the data drive, but any launcher registrations, services or drivers written to C: are temporary.

Use `shutdown /s /t 0` inside Windows for a full shutdown. Ctrl+C once sends the guest a power-button request. A second Ctrl+C is an emergency power cut and can damage the writable NTFS filesystem. After an observed guest shutdown and successful flush, dual-run asks UDisks to mount a previously mounted volume again with host defaults (read-only if originally read-only). A forced cut or unconfirmed shutdown leaves it offline for examination. A volume originally offline stays offline.

The background profile uses KVM, up to four lower-priority vCPUs, 4–6 GiB of RAM by default, and a 2 GiB disposable C: overlay. It needs the Python hivex bindings. Run from a checkout using `PYTHONPATH=src /usr/bin/python3 -m dual_run` followed by the same arguments. The CLI discovers a locally configured bundle at `.runtime` in the checkout or `$XDG_DATA_HOME/dual-run/runtime` (normally `~/.local/share/dual-run/runtime`). Each points to the extracted directory containing `bin`, `lib`, and `share`. With no configured bundle, it uses system tools and firmware. `--runtime` is an optional override.

## Secondary GPU

Add `--gpu <PCI-address>` to attach an already prepared secondary GPU and its companion PCI functions. The launcher checks IOMMU isolation and access to the VFIO group before any disk handoff. Host driver binding and display routing are administrator setup. An external output wired to the GPU can display the guest once its driver loads. The ordinary QEMU window still uses emulated VGA. The temporary Windows system disk also discards driver installations.

## Compatibility

The initial target is x86-64 Linux with KVM and a graphical QEMU backend, UEFI Windows on plain NTFS, and an EFI System Partition on the same GPT disk. This implementation handles either partition order and requires 512-byte logical sectors. Firmware discovery covers common distribution paths. Use `--ovmf-code` and `--ovmf-vars` together for another matching pair.

Direct data-disk attachment and GPU passthrough are pending hardware validation. Encrypted Windows volumes and cross-disk boot layouts are outside the current implementation.
