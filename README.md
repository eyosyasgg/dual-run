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

## File drop prototype

Run `./dual-run launch --file-drop` from a graphical Linux session. Add `--attach-volume <volume-label>` if Windows also needs a separate writable disk. The drop panels use GTK 4.8 or newer, the system Python GObject bindings, socat, xdg-open, and mtools. Windows uses its built-in Windows PowerShell and WinForms.

1. In Windows File Explorer, open the **DUALDROP** USB drive and double-click **Open.cmd** as your normal user.
2. To send from Omarchy, drag files from its file manager onto the Omarchy drop panel. Click **Receive files** in Windows. Open the received folder from the Windows panel and drag or move the files wherever you need them.
3. To send from Windows, drag files from File Explorer onto the Windows drop panel. Click **Open received files** in the Omarchy panel to see the copies in your file manager.

Each direction copies regular files up to 2 GiB per file. Drop files individually or in a selection. Folder transfers and drops onto arbitrary windows inside the guest are outside this prototype. Large transfers can occupy the Windows panel until they finish. Received copies are staged under Windows Documents or Linux Downloads in **DualRun Received**. Restarting the Windows panel can offer files already received again. The Windows inbox follows the system disk's write mode, so move anything you need out of a disposable overlay before shutdown.

The service runs on host loopback and is reachable from the guest through restricted QEMU user networking. The read-only USB drive carries a fresh per-launch token. Keep that drive private to the session. No Windows login prompt or Samba share is used for these transfers. The Linux drafts queued for download are removed when the VM exits.
