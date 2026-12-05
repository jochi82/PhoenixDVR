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
- Review the internal HDD read-only. Refuse an existing installation and never
  format or repartition the HDD. New installation requires configuration approval.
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

Removing USB provides stock fallback only if the original firmware selection is
usable and normal RUNLEVEL is selected. Discovery retries and terminal utilities
are recovery aids; they are not a universal recovery guarantee. Slot-1 installation
and the newest terminal handoffs still require hardware validation.

The installed Alpine root lives in `phoenix-user-system/root` on the existing HDD.
The initial installer still runs in RAM and never repartitions the disk. User APKs
and their state remain across boots and code updates. Keep the matching update.py
helper beside the EXE: HDD-root updates retain the backing mount and request an
init-managed reboot, while RAM recovery can unmount the HDD. A leftover user-root
directory blocks an initial install rather than silently adopting old state.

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
read-only HDD review and package verification, before configuration approval or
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
