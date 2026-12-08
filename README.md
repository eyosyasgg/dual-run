# dual-run

A Linux CLI prototype for booting an existing Windows installation inside QEMU/KVM. By default, guest writes to the existing Windows NTFS system partition persist into native Windows. Use `./dual-run` or `./dual-run launch`. Use `./dual-run launch --overlay` for a disposable system disk. An explicitly attached data volume receives real writes in either mode. The EFI copy, guest firmware variables and virtual TPM are session-private. Avoid enabling BitLocker with this temporary TPM. Use a full Windows shutdown before switching environments and keep a recoverable backup for direct-write testing.

## Reference system and resource budget

The prototype booted Windows 11 from its existing NVMe partition on an Omarchy laptop using QEMU/KVM.

| Resource | Reference laptop | Windows guest |
| --- | --- | --- |
| CPU | Intel Core i5-12450H, 8 cores and 12 logical CPUs | 4 vCPUs by default, scheduled alongside Linux applications |
| Memory | 15.3 GiB visible to Linux | 4 GiB by default, or 4–6 GiB in background mode depending on available host memory at launch |
| Graphics | Intel UHD Graphics and NVIDIA GeForce GTX 1650 Mobile | Emulated VGA by default. GPU passthrough requires explicit setup. |

A 4 GiB guest allocation is about 26% of this laptop's visible RAM. At 6 GiB it is about 39%. QEMU and Linux applications also consume memory. These figures describe configured capacity. CPU utilization, peak resident memory and application performance have yet to be benchmarked.

## Install

### Desktop launcher on Arch Linux and Omarchy

Install the x86-64 package from the GitHub release with `sudo pacman -U ./dual-run-0.2.0-1-x86_64.pkg.tar.zst`. Open **Dual Run** from the application menu or run `dual-run-gui`. The package includes the CLI. A working QEMU runtime and firmware are still required; an existing bundle can be linked at `~/.local/share/dual-run/runtime` or selected under **Advanced**.

Choose session options, select partitions and optional hardware under **Devices**, then review the command and click **Launch Windows**. The session terminal handles privilege prompts, reports boot errors, and controls shutdown. Device discovery is read-only. The GUI starts with persistent Windows writes, automatic boot partition detection, and optional attached devices disabled.

To build the same package locally from a committed checkout, install base-devel, Qt 6 base and declarative development files and the package dependencies, then run `./packaging/build`. The package is written to `dist/`.

### CLI installation

Use Python 3.10 or newer. From the project directory, install the CLI with `pipx install .`. The host needs util-linux, QEMU system x86, qemu-img, OVMF, mtools, ntfs-3g, swtpm, and access to KVM. The optional host mount command uses UDisks2.

## Select and launch

1. Run `dual-run list` to see disks, partitions, filesystem types, labels, partition IDs, and mount points. NTFS data volumes appear as candidates because their filesystem type alone cannot identify Windows.
2. Use `dual-run launch` when there is one Windows candidate and one EFI candidate on its disk. With multiple candidates, use `dual-run launch --windows <windows-partition> --efi <efi-partition>`. Both selectors accept device paths or partition IDs from the listing.
3. Choose guest resources with `--cpus 4 --memory 4` (GiB). Use `--scratch <directory>` to place temporary files on a filesystem with space for the EFI copy and guest writes. The default uses Python's temporary directory, which can be RAM-backed.
4. To inspect a data partition separately on Linux, run `dual-run mount <partition>`. This requests a read-only host mount. To release it later, use `udisksctl unmount -b <device-path>`.

Launch takes exclusive handles. Persistent mode probes the offline Windows volume for NTFS write mountability. The physical EFI source is opened read-only. It checks for the Windows SYSTEM hive, the Microsoft boot manager, and its BCD store. Where necessary, sudo opens the source handles. QEMU runs as the invoking user. If a source is already mounted, launch stops and leaves the mount in place.

## Background boot with a local Windows data drive

From the checkout, use `./dual-run launch --attach-volume <volume-label>`. An attached volume selects the background compatibility profile automatically. The selector also accepts a partition UUID or device path. Close host applications and terminals using that volume first. Use a full Windows shutdown before switching between native Windows and the VM if Windows used the volume. Files on the attached volume, including deletions, are real and survive reboot.

The launcher verifies the boot inputs, unmounts the data partition normally through UDisks, checks NTFS write mountability, and acquires an exclusive writable descriptor. It presents the existing filesystem behind a second SATA disk with a temporary GPT. Windows assigns its drive letter. If Windows asks to initialize or format the disk, cancel and shut down. Game files on the attached drive persist in both modes. Registrations, services and drivers on C: persist with the default launch mode.

Use `shutdown /s /t 0` inside Windows for a full shutdown. Ctrl+C once sends the guest a power-button request. A second Ctrl+C is an emergency power cut and can damage the writable NTFS filesystem. After an observed guest shutdown and successful flush, dual-run asks UDisks to mount a previously mounted volume again with host defaults (read-only if originally read-only). A forced cut or unconfirmed shutdown leaves it offline for examination. A volume originally offline stays offline.

The background profile uses KVM, four lower-priority vCPUs by default, 4–6 GiB of RAM by default, and persistent C: writes by default. With --overlay, background mode caps the temporary overlay file at 2 GiB. It needs the Python hivex bindings. Run from a checkout using `PYTHONPATH=src /usr/bin/python3 -m dual_run` followed by the same arguments. The CLI discovers a locally configured bundle at `.runtime` in the checkout or `$XDG_DATA_HOME/dual-run/runtime` (normally `~/.local/share/dual-run/runtime`). Each points to the extracted directory containing `bin`, `lib`, and `share`. With no configured bundle, it uses system tools and firmware. `--runtime` is an optional override.

## Display size

The launcher uses four guest vCPUs by default. It advertises the preferred mode of an enabled host display to Windows, with the laptop panel taking priority. Use `--resolution 1920x1080` to select a mode explicitly and `--fullscreen` to start the console fullscreen. Windows controls the final guest mode. If it retains a different resolution, select the advertised mode in Windows Display Settings. The VGA console uses a fixed guest mode while the window resizes.

## Secondary GPU

Add `--gpu <PCI-address>` to attach an already prepared secondary GPU and its companion PCI functions. The launcher checks IOMMU isolation and access to the VFIO group before any disk handoff. Host driver binding and display routing are administrator setup. An external output wired to the GPU can display the guest once its driver loads. The ordinary QEMU window still uses emulated VGA. Driver installations on C: persist in the default mode.

## Compatibility

The initial target is x86-64 Linux with KVM and a graphical QEMU backend, UEFI Windows on plain NTFS, and an EFI System Partition on the same GPT disk. This implementation handles either partition order and requires 512-byte logical sectors. Firmware discovery covers common distribution paths. Use `--ovmf-code` and `--ovmf-vars` together for another matching pair.

Direct data-disk attachment and GPU passthrough are pending hardware validation. Encrypted Windows volumes and cross-disk boot layouts are outside the current implementation.

## Drag a file from Windows Explorer to Omarchy

Run `./dual-run launch --background --drag-out` and sign in. To try it with a disposable Windows system volume, add `--overlay`. The launcher boots a small local Linux helper in QEMU before Windows. It checks NTFS write mountability, installs and verifies a command file in the guest's common Startup directory, then exits. This uses the selected Windows disk or its overlay. The helper requires the running kernel's readable vmlinuz and modules, cpio, kmod, ntfs-3g tools and Bash. The viewer uses GTK 3 development files, a C compiler, pkg-config and socat.

If Windows left NTFS hibernated or unclean, the helper first looks for an installed agent using read-only access. Sign in with the same Windows account if it finds the earlier per-user shortcut. If installation is still needed in disposable mode, dual-run opens Windows in the existing overlay. Run `shutdown /s /t 0` inside that guest when prompted. After a confirmed shutdown, the launcher checks NTFS again and continues in the same overlay. This recovery applies only to that disposable session.

Wait for **Windows Explorer drag agent ready.** in the Omarchy terminal. Place a writable Omarchy folder to the right of the windowed QEMU display. Drag one small local file from Explorer, pause at the right edge of the guest desktop, and keep holding the left button until you reach the destination. Release over empty space and verify the copied file. Drag-out currently supports one regular file up to 16 MiB per gesture.

With persistent Windows writes the common Startup entry stays on C:. Its firmware check enables the agent only in a VM launched with `--drag-out`. For troubleshooting, the terminal reports when provisioning finishes, when Windows contacts the host, and when the agent is ready. The guest logs startup and transfer errors in `%LOCALAPPDATA%\dual-run-drag.log`. The common Startup entry is `DualRun-Explorer-Drag-v2.cmd` in `shell:common startup`. The older browser-installed shortcut in `shell:startup` can be removed.

## Chrome, a data volume and Rufus

Plug the flash drive into Linux before launch. Run `dual-run list-usb` to check its model and capacity, then `dual-run launch --overlay --network --attach-volume <volume-label> --usb`. Pick the matching flash drive from the numbered list. Scripts can pass its whole-disk path with `--usb /dev/disk/by-id/usb-...`. Omit `--usb` for browsing with only the data volume attached.

Windows gets outbound networking through QEMU NAT and a separate removable USB mass-storage device backed by the whole selected stick. Common Linux desktop mounts on the stick are unmounted before handoff. In Rufus, select the USB device by capacity. Starting Rufus's write erases the stick. The USB stick and attached data volume persist with `--overlay`; only Windows system-volume edits are disposable. After Rufus finishes, shut down Windows before unplugging the stick. Reconnect it for Linux to discover the new partition table.
