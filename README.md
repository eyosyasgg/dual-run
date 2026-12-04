# dual-run

A Linux CLI prototype for booting an existing Windows installation inside QEMU/KVM. By default, guest writes to the existing Windows NTFS system partition persist into native Windows. Use `./dual-run` or `./dual-run launch`. Use `./dual-run launch --overlay` for a disposable system disk. An explicitly attached data volume receives real writes in either mode. The EFI copy, guest firmware variables and virtual TPM are session-private. Avoid enabling BitLocker with this temporary TPM. Use a full Windows shutdown before switching environments and keep a recoverable backup for direct-write testing.

## Install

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

Launch a windowed session with `./dual-run launch --background --drag-out`. Add `--overlay` for a disposable Windows test. The host needs GTK 3 development files, a C compiler, pkg-config and socat.

1. **First use per Windows account:** use a persistent session (omit `--overlay`). In the guest, open **http://10.0.2.4:8765/** and run the downloaded `dual-run-drag.cmd` once. It installs a per-user Startup shortcut, then starts the agent immediately. In later sessions just launch with `--drag-out` and sign in. The Omarchy terminal prints **Windows Explorer drag agent ready.** The shortcut checks the VM's firmware marker before contacting the launcher and checks the agent's SHA-256 digest before running it. Installation performed in an overlay lasts only for that trial.
2. Place the Omarchy file manager to the right of the windowed QEMU display. Open a writable destination folder. In Windows Explorer, hold the left button on one small local file and drag it slowly across the right edge of the guest desktop. Pause briefly at that edge to allow the file to transfer, keep holding, and release over empty space in the destination folder.
3. Verify the file opens in Omarchy and the original remains in Explorer. The prototype copies one regular file up to 16 MiB per drag. It stages the bytes privately on Omarchy until the VM exits. For startup errors, see `%LOCALAPPDATA%\DualRunDrag\startup.log`. To uninstall, delete **Dual-run Explorer drag** from `shell:startup` and remove `%LOCALAPPDATA%\DualRunDrag`.

The viewer-to-Nautilus handoff has been exercised under Wayland with a simulated guest offer. The live Windows Explorer part still needs verification on Windows.
