# Building Phoenix Device Setup

Run commands from the repository root. All project paths below are relative to it.

## Requirements

- 64-bit Windows with Windows PowerShell and .NET Framework 4.x build tools.
- Python 3.12 or later, available as `python`.
- Windows OpenSSH Client for key-generation tests.
- Git Bash for shell integration tests. It is discovered through PATH or Git.

## Runtime inputs

Place a compatible installer archive at `inputs/installer.zip`, then import its
runtime dependencies:

```powershell
python tools/import-runtime.py --archive inputs/installer.zip
```

The importer verifies the asset hashes in `BASELINE.json` and writes them to
`inputs/runtime`. The `runtime/` directory contains the editable application and
provisioning source used when assembling those dependencies.

## Build

```powershell
python tools/build-from-baseline.py --output build/usb-payload
powershell -NoProfile -File tools/build.ps1 -Output build -Python python
```

The Windows executable is `build/PhoenixSetup.exe`. Its USB payload is under
`build/usb-payload`. The build script uses an optimized release configuration and
runs the C#, GUI and USB-formatting checks.

The installer does not partition or format its SATA/external USB storage drive.
Prepare replacement disks separately with a first XFS partition compatible with
the DVR's Linux 4.1 kernel (legacy XFS v4; modern default features may not work).
Eligible drives require at least 64 GiB and 512-byte logical sectors. The USB
payload does not include storage formatting tools; the old `--storage-tools`
build option is removed. Boot-stick FAT32 preparation on the PC is unchanged.
The payload output must be a new directory.
The HDMI page offers F2/local confirmation to enable its USB-keyboard
root shell. Add `--local-terminal` to pre-enable it for a debug build, or
`--no-setup-hdmi` to disable HDMI entirely. These options
are included in the generated boot entries and payload checksums. Prepare the USB
again and use the matching new EXE (payload protocol 7); an old EXE rejects it.
Use `--output` for a separate build; released payloads must not be edited in place.

The RAM display also needs `local_keyboard.py` in the stage-1 script copy and
both payload builders. It reads Linux evdev keyboards outside Chromium and
reports detection/activity on HDMI. Stage 2 starts paired, key-only SSH before
storage review and reports its address/fingerprint to Connect a terminal on the
PC. Updating only the desktop EXE does not deploy either change: update USB and
boot the new RAM image once. Retain per-device `phoenix/setup-network.json` and
the original PC setup session when refreshing a paused installer stick; never
include that paired metadata in distributions.

C# builds use `/optimize+ /debug-`. Native builds use optimization, `-g0` and
compiler prefix maps for reproducible source paths; retain symbols required by
runtime loaders. Distribute release binaries without separate debug files.

## Test

```powershell
python -B -m unittest discover -s tests
```

The tests cover boot selection, dependency discovery, storage guards, transport
protocols and package validation. Hardware-dependent installation paths require
separate device testing.
Run the complete bootstrap Python suite on Linux, where the PTY/evdev, shell
integration and IANA timezone data are available. The Windows build separately
runs C# checks, GUI responsiveness and simulated boot-stick preparation checks.

## Package

```powershell
python tools/package-distribution.py --exe build/PhoenixSetup.exe --payload build/usb-payload --source . --upstream inputs/installer.zip --destination dist --name phoenix-setup
python tools/package-source.py --output dist/phoenix-source.zip --installer dist/phoenix-setup.zip
```

The distribution tool produces an installer ZIP and a separate source ZIP. Binary
dependencies are supplied separately from source. Package checks verify file
hashes and executable format metadata. Upstream artifact records are in
`tools/baseline-upstream-exceptions.json`.
Use `--update path/to/phoenix-update-VERSION.tar.gz` to include a signed update
beside the EXE for the guided update flow. The packager verifies its signature
against the project's public key before including it. Helper scripts in `scripts/`
are required application files and are included automatically.

The Phoenix DVR native and application sources are provided in the separate
`phoenix-dvr-source` archive. Its `BUILDING.md` covers the Linux cross-compilation
environment and rebuilding the runtime. This Windows project assembles runtime
inputs; it does not compile the DVR's native components.

## Apply updates to an installed device

The **Apply update** tab uses the household LAN and the device's current IPv4
address. It looks for prior installation/update logs to recover the original SSH
key and host fingerprint. Installation transport addresses are not assumed to be
current LAN addresses. Users can enter an address and a root password/key
passphrase, or choose an OpenSSH private key. Passwords remain in memory and are
passed to OpenSSH through a private current-user pipe; they are not stored in
logs, command lines or session JSON.

Choose a Phoenix update `.tar.gz`, then **Connect and stage update**. The GUI pins
the SSH host identity before authentication. A custom publisher public key can be
selected explicitly; unsigned packages require a separate risk acknowledgement.
A failed signature is rejected. After staging, **Apply staged update** checks
Tvheadend and asks for confirmation. The device rechecks active/imminent
recordings immediately before shutdown and blocks activation if status is unknown.

The worker is shipped in `scripts/update.py` beside the EXE and checked against
its compiled SHA-256 before use; an existing installation does not need a
previously installed updater. Keep the complete extracted ZIP together, including
both helper scripts. SSH transfer uses standard input, so the box does
not need an SFTP server. The signed package is built using the separate DVR source
project's `tools/package-update.py`. Base-image/firmware updates and settings-schema
migrations are outside update format 1.

Keep the device powered and its normal boot USB connected. Detached staging and
activation continue after PC disconnects. Reopen the saved session using **Load
previous installation details**, then **Check update status**. Settings snapshots
and the previous core stay privately on the HDD; rollback retains current
recordings, settings and credentials. Rollback requires SSH access; an early boot
failure or unreachable device still needs recovery. No hardware-proof or automatic
watchdog recovery is implied by host tests.

## Runtime file formats

Device scripts use UTF-8 and LF line endings. `SHA256SUMS` uses ASCII, LF endings
and no byte-order mark. The build tools generate these files automatically.
Linux runtime paths are absolute where required by the DVR's operating system.

## Release packaging checks

Include the project LICENSE in every source archive. Exporters must reject a
project tree whose LICENSE is missing or empty. Do not publish internal handovers,
private keys, device sessions, input images or native build receipts as source.
Use the current release identifier consistently in the frontend, installer,
project metadata and runtime manifest. A repacked clean-boot tar must use its
MANIFEST.json id as its single top-level directory, not a previous input name.
After changing runtime metadata, regenerate the inner SHA256SUMS, USB SHA256SUMS,
payload.json, exported source input receipts, source SHA256SUMS and ZIP sidecars.
Pin exported INPUTS.json/BASELINE.json to the final companion installer; preserve
the maintained original input receipt used to import the upstream build assets.
Check all nested hashes and source/runtime comparisons from fresh ZIP reads.
Verify the signed update against the shipped public key. Keep its bytes unchanged
when only packaging/catalog documentation changes; sign again only if signed
update content changes. Keep source/development aliases byte-identical.

The tuner manager is a standalone Phoenix NxClient program; there is no
blit_client patch recipe in the current runtime. The dependency manifest still
harvests and verifies the original blit_client unchanged. Vendor libraries remain
required. The HTML frontend defaults to phoenix-player; stock play and preloads
remain available as a fallback. Do not describe this as removing all vendor code.

## Source receipts and rollback acceptance (29 November 2026)

Export source only after the final companion installer ZIP exists. Pass that ZIP
with `--installer`; the source exporter requires it when an input receipt exists.
It computes the exported receipt hashes from the ZIP and never rewrites the
maintained import receipt. The Windows distribution packager passes its newly
built installer automatically. Always check BOTH exported receipts: Windows
`BASELINE.json` and DVR `INPUTS.json`. Reopen the exports, verify SHA256SUMS and
sidecars, and run their importers against the final installer into fresh temporary
directories. Copy the Windows source/development alias byte-for-byte and generate
its filename-specific sidecar. A source ZIP's own checksums cannot detect stale
companion hashes.

After changing the updater, synchronize the DVR provision worker, Windows helper
and runtime mirror; rebuild the EXE to pin the helper's new hash, rebuild the
runtime, and sign the changed update with the existing publisher key. A source
correction alone does not update an already shipped EXE or signed tarball.

Rollback must remain `rollback-awaiting-reboot` until a different activation boot
ID is observed, the retained release/version is running, and the same UI,
Tvheadend, display-startup and tuner-manager checks used for forward activation
pass. Record the boot ID immediately before activation, not at upload time.
Only then persist `rolled-back` with `rollback_confirmed=true`. An old worker's
unverified `rolled-back` state is not success; missing activation identity needs
manual recovery verification. Test failed services after SSH returns, a wrong
running version, no reboot, and preservation of credentials and recordings.

The preview33 Defender detection remains unresolved. Do not describe source
review, helper hash checks or update signing as antivirus clearance or Windows
Authenticode signing. Keep build/test evidence separate from device acceptance.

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

## Release filenames

Release archive names use phoenix-dvr-YYYY-MM-DD-buildNN, with no preview label.
The base .zip is the complete Windows installer and USB payload. The
-windows-source.zip and -development.zip are byte-identical Windows source
exports; -source.zip is the separate DVR source export. Signed updates use
phoenix-update-YYYY-MM-DD-buildNN.tar.gz. Publish filename-specific SHA-256
sidecars for every archive. Release/version metadata must identify the same build.
