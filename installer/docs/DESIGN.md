# Boot and storage design

The source archive contains the Windows installer, target bootstrap, build tools
and tests. Runtime images and compiled applications are supplied separately.
Project paths in this document are relative to the source archive root.

SSH host discovery uses Windows ssh.exe with Curve25519 key exchange and an
Ed25519 host key. Windows ssh-keyscan builds can advertise an unsupported hybrid
key exchange and fail before authentication. The probe disables credential
authentication, agents, forwarding and remote sessions, and records only the
public host key in a disposable known-hosts file. That discovery file is not a
trusted device identity: updates still compare the fingerprint with the saved
identity or request explicit first-use trust, then connect with strict host-key
checking. Recovery compares the saved fingerprint. Probe files are removed on
success, failure and cancellation; user SSH configuration and known_hosts stay
unchanged.

- Import hash-pinned runtime assets from `inputs/installer.zip` into
  `inputs/runtime` with `tools/import-runtime.py`.
- Preserve the DVR's selected kernel and root slots throughout installer boot,
  dependency harvesting and normal Phoenix boot. Support slots 0 and 1 while
  retaining kernel-version, memory-layout and module-version validation.
- Resolve the selected stock root using verified GPT labels and kernel partition
  geometry. Mount eMMC filesystems read-only without journal replay.
- Use the prepared first FAT32 USB partition for BOLT entry scripts. Run the
  initial Linux environment from RAM. Preserve the original kernel/root selectors
  and verify normal RUNLEVEL before enabling the Phoenix USB boot route.
- Review the selected SATA or external USB storage read-only. Refuse an existing
  installation. Storage must have a compatible XFS first partition prepared
  separately; Setup never partitions or formats it. Installing into an existing
  XFS volume retains unrelated files. New installation requires configuration approval.
- Keep TV preferences and recordings on the HDD independently of core upgrades.
- Provide UART terminal handoff and direct Ethernet factory-terminal access.
  Exiting factory mode changes RUNLEVEL only and verifies both environment copies.
- Existing-installation SSH access uses the bundled server in RAM with key-only
  authentication. Private keys and per-device logs stay in the operator's local
  session directory and must never enter release archives.
- Save direct-link addresses, device identity, firmware review and a session token
  locally before changing the boot hook. Reconnect restores the PC address and
  authenticates against the same device. The RAM bridge owns one installer child,
  keeps its input open across disconnects and replays status without retaining
  credential input. It remains available while the RAM environment is powered on.
- Reopening an existing-installation SSH session uses its original key and checks
  the saved host fingerprint. Existing PC addresses are reused only on the saved
  interface and subnet; borrowed addresses are not removed by cleanup.
- Copy dependency trees and manifest entries generically. No individual remote
  map filename is special-cased by the Windows source.
- Required target configuration uses presence-only manifest entries. Its actual
  source/copy hashes are verified locally; firmware and libraries retain their
  reference-hash checks.
- Validate generated payload checksums using LF-only checksum files. Build with
  debug generation disabled and audit new binaries before distribution.
- Repair checkpoints retry only a named operation. USB, network, free-space and
  busy-mount failures pause for a nonce-bound user decision over UART or Ethernet.
  The bridge retains pending repair prompts across reconnects. Existing folders
  must pass the same read-only guard after operator maintenance; never bypass it.
- Once cutover commits the core, repairs only finish boot files, receipts and
  unmounts. Never retry the complete installer after a write-phase failure.
  UART entries explicitly select UART regardless of old network metadata.

During fresh setup, Connect asks the user to leave the Phoenix USB stick out.
After factory discovery and device verification, Find DVR prompts for insertion
while the DVR stays powered on. This prevents an already selected USB boot hook
from interrupting factory-mode discovery. Reconnect does not show this prompt.

Install includes **Connect a terminal** in both new and recovery setup flows,
including paused checkpoints. Its read-only instructions dialog keeps the
installer transport active. Confirmed maintenance SSH access with the original
private key provides a copyable PowerShell command and expected fingerprint.
Paths are quoted for PowerShell, identity selection is explicit, and host-key
checking remains enabled with a session-local known-hosts file. Without confirmed
SSH access, the dialog explains the HDMI F2/F2 terminal and F3 return to status.
After initial firmware and network validation, stage 2 requests the paired PC's
maintenance public key and starts RAM-only, key-only SSH before any storage
selection. Its address and host fingerprint are reported to the PC and retained
by the reconnect bridge. Storage-review errors therefore leave both the installer
and SSH available. SSH failure is reported without bypassing storage checks or
ending the paired installer. This does not release the UART connection.

Temporary Alpine reconnect resolves the saved PC adapter by both its interface
ID and MAC address, independently of the Find DVR dropdown. Renaming the port or
changing its interface index does not change its identity. Missing, changed or
ambiguous adapters are refused. Rebooting loses RAM checkpoints; reconnecting to
a fresh temporary Alpine boot repeats validation using the retained USB network
metadata and saved PC session.

Storage-review failures (including an erase refusal for missing serial/WWID)
return the PC to **Ready to install** while retaining the same RAM installer,
paired connection, firmware review and harvested dependencies. Clicking
**Install Phoenix** acknowledges a nonce-bound checkpoint and performs fresh USB,
disk and filesystem checks. It does not boot Linux again. A read-only mount from
the previous review is released before scanning, even if that disk was detached
and prepared elsewhere. Drives needing formatting must be prepared separately.
Cancelling a storage/configuration dialog returns to Ready.

Unexpected errors after installation writes keep the session paused for recovery;
they never replay staging or cutover. Even an exited installer child leaves the
Ethernet bridge connected and its failure checkpoint available. Only explicit
Stop ends a paused session; it sends a negative checkpoint decision and records a
stopped event. Reconnect retains pending checkpoint IDs, policy and device identity.
Completed sessions retain their normal completion behavior. Powering off the DVR
necessarily loses the temporary RAM environment.

Removing USB provides stock fallback only if the original firmware selection is
usable and normal RUNLEVEL is selected. Discovery retries and terminal utilities
are recovery aids; they are not a universal recovery guarantee. Slot-1 installation
and the newest terminal handoffs still require hardware validation.

## Replacement and external storage

The RAM installer offers eligible internal SATA and external USB disks separately
from the installer stick. The selected disk holds the complete Phoenix system,
applications, settings and recordings. An internal SATA disk is not required when
external USB storage is selected. Connect the boot stick to its original boot
port and the external HDD to the other USB port; retain both for normal boot.
BOLT still requires the boot stick at its existing `usbdisk0` route, so port and
controller enumeration require hardware acceptance.

Eligible disks have at least 64 GiB and 512-byte logical sectors. A first XFS
partition can be used without erasing unrelated files. A blank/replacement drive
must be prepared separately: an aligned GPT first partition with legacy XFS v4
compatible with the DVR's Linux 4.1 kernel. Modern XFS defaults may enable
unsupported features; NTFS, exFAT and FAT32 storage partitions are unsuitable.
The disk-selection dialog shows blank disks but enables installation only for
an offered XFS disk. It has no erase controls. Both the PC protocol and RAM
backend reject every initialize/erase request, even with an old exact approval.
No formatter bundle is shipped or executed by the installer.

Selection is bound to a fresh request ID. The installer excludes its own USB
parent disk, mounted disks/partitions, swap and active device holders. It rechecks
the transport, model, available serial/WWID, geometry and block identity before
using the drive. A prepared drive does not require a serial solely for erase
approval, since erasing is no longer supported. UUID and installation identity
checks remain. Stock firmware slots and eMMC remain protected.

New installations record the XFS UUID, physical identity and a random installation
token. Boot searches read-only without journal replay for the matching token;
the RAM selector additionally checks model, serial and geometry before mounting
the system drive. Duplicate matching tokens stop boot. Normal runtime and update
checks verify the mounted drive's UUID and physical policy. Linux disk letters can
change across boots. Existing installations without this policy retain their
original `/dev/sda1` restriction. Moving an installed system to a different disk
is not an automatic migration feature.

Identity-bound installations reject legacy updates that would restore sda-only
boot or runtime scripts. New signed update manifests declare `storage_policy`
`identity-v1` and include the storage helper, resolver, mount service and boot init.
This compatibility check runs before staging or service shutdown.

The installed Alpine root lives in `phoenix-user-system/root` on the existing HDD.
The initial installer runs in RAM; only explicitly approved replacement preparation
repartitions a disk. User APKs
and their state remain across boots and code updates. Keep the matching update.py
helper beside the EXE: HDD-root updates retain the backing mount and request an
init-managed reboot, while RAM recovery can unmount the HDD. A leftover user-root
directory blocks an initial install rather than silently adopting old state.

## Setup HDMI and local terminal

After verifying the payload and selected firmware dependencies, setup attempts to
start the existing NEXUS display server and vendor browser from a verified RAM
copy. This happens before storage selection and works without an internal HDD.
The screen shows setup status, failures and the current IPv4 addresses. UART setup
obtains DHCP before storage selection; Ethernet setup retains its PC direct link.
An address shown during setup may belong to that temporary link.

The HDMI worker runs independently; its failures are logged while setup continues.
It needs the target's own
compatible display module, runtime and browser, so it cannot show errors before
dependency verification or a failed first-stage boot. RAM capacity is checked
before copying display dependencies. Logs are in
`/var/lib/phoenix/display/setup-hdmi.log` and `/var/log/nexus-display.log`;
the latest safe status is `/run/phoenix-setup-status.json`. Passwords and
configuration bodies are excluded. `phoenix.setup_hdmi=0` disables the attempt.

The HDMI page always shows **Enable local terminal (F2)**, fixed at the bottom
so a long error cannot hide it. F2/the button first shows an on-screen root-access
notice; pressing F2/confirming again enables the shell. F3 returns to setup status
without stopping the installer. No special boot flag is needed. The optional
`phoenix.local_terminal=1` flag pre-enables it for deliberate debug builds.
Keyboard input nodes are available to the page before shell activation, but no
PTY shell is spawned until the user opens it. The terminal runs in temporary RAM, separately from
the installer input. The page's API listens only on `127.0.0.1:19982`, checks Host
and requires an unpredictable token for enabling the shell and sending input. This is a basic PTY debug shell,
not a full terminal emulator. A Linux evdev reader now handles physical keyboards
independently of the vendor browser, including hotplug. It identifies keyboard
key capabilities and exclusively grabs matching event nodes to avoid duplicate
browser input; IR receivers and mice are excluded. F2 needs two separate presses
before root activation (autorepeat cannot confirm); F3 returns to status without
ending the shell or installer. Basic US keys, Shift/Caps Lock, Ctrl combinations
and navigation are translated to PTY bytes. The page polls the same terminal
view state and reports keyboard detection and time since input, never typed text
in diagnostics. Browser key/mouse handlers remain a fallback. Linux HID/evdev
availability and device input still need hardware acceptance. With both USB ports occupied by storage,
a keyboard requires a compatible powered hub.

## USB boot entry and stick tools (preview32)

After a successful install the USB holds the Phoenix boot entry (phoenix/boot.txt
and the bKR.txt named by STARTUP) plus its own copy in phoenix/phoenix-boot/. The
installation receipt carries the entry, so Setup saves it on the PC under
%LOCALAPPDATA%\Phoenix\UsbBoot (latest and dated copies). Fix a problem offers
Create a new USB stick (the verified payload, then the saved entry) and Change
bootup: recovery writes the payload's own temporary-Alpine entries back (after
keeping the Phoenix entry on the stick and the PC); Boot Phoenix restores the kept
entry. Optional network settings from the configuration dialog are validated by
the package's phoenix-network and written as phoenix-pvr/settings/network.json.
The completion page shows SSH, Tvheadend and viewing-app details for the address.

preview33: USB sticks are listed through WMI inside the app (System.Management) rather
than a PowerShell child. Formatting still uses PowerShell's Storage module, with the
readable script sent on standard input instead of an encoded command line. The DVR
source receipt (INPUTS.json) pins the clean-boot package exactly as shipped in the
companion installer's payload (the payload builder repacks it from runtime/ source).


## Release review corrections (29 November 2026)

Source exports bind input receipts to an explicitly supplied final installer ZIP;
maintained upstream receipts stay unchanged. Both source import paths are release
gates. Runtime rollback now separates directory exchange from successful boot:
it records the activation boot ID and target version, waits for the expected core
and a new boot, then verifies application health before reporting success. Legacy
rollback states without boot evidence remain unconfirmed. Rebuild the EXE, helper,
runtime and signed update together to deliver this change.

preview34: Npcap's wpcap.dll is linked by name with System32\Npcap added to the DLL
search path (no LoadLibrary/GetProcAddress lookups), and the application manifest
requests administrator, so Phoenix Setup never restarts itself with runas. The build
compiles a second asInvoker copy (PhoenixSetup-checks.exe) only to run the self-tests
without an elevation prompt, then deletes it.

## Bootstrap source loading (preview35)

Stage 2 explicitly loads packaged Python source, including extensionless commands
such as phoenix-network. Network validation initializes in temporary Alpine after
package verification, before storage selection, configuration approval or
HDD writes. The host regression tests import the packaged validator and exercise
valid and invalid network settings; device installation still needs hardware testing.

## USB discovery

Discovery queries MSFT_Disk, MSFT_Partition and MSFT_Volume directly in
root/Microsoft/Windows/Storage using System.Management; it does not launch
PowerShell or traverse legacy partition associations. Enumeration uses a shared
30-second query budget and checks cancellation between provider operations and
rows. Provider calls may remain blocked until their enumeration timeout.

Boot, system, offline, read-only and oversized disks are excluded. Legacy
Win32_DiskDrive USB identity and size are retained for the existing formatter's
independent identity checks; disagreeing disk numbers are never remapped. RAW,
MBR and GPT media without drive letters remain selectable for explicit formatting.
Failed device queries skip that device and record full exception details in
events.log; missing volume details leave the filesystem unknown. Formatting
still requires its existing identity checks and a verified MBR/FAT32 first
partition. Tests exercise the discovery policy with injected provider results,
including identity mismatches, unlettered media, protected disks and query failures.
Physical USB discovery and preparation require Windows hardware validation.
