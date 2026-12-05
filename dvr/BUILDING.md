# Building Phoenix DVR

Run commands from the extracted source root. Project paths are relative to that
root; absolute Linux paths in runtime scripts refer to the DVR filesystem.

## Linux build environment

Use a Debian or Ubuntu Linux machine, VM, or WSL2 distribution. Keep the working
tree on the Linux filesystem. Windows alone cannot run the ARM build recipe.
Install the host compiler, ARM hard-float cross tools and Python:

```sh
sudo apt-get update
sudo apt-get install build-essential gcc-arm-linux-gnueabihf binutils-arm-linux-gnueabihf python3 tzdata ca-certificates openssh-client
```

Confirm the tools are available:

```sh
python3 --version
gcc --version
arm-linux-gnueabihf-gcc --version
arm-linux-gnueabihf-readelf --version
```

Python 3.12 or later is required. No third-party Python modules are needed.

## Runtime inputs

Place the compatible Phoenix installer archive at `inputs/installer.zip`:

```sh
python3 -B tools/import-runtime.py --archive inputs/installer.zip
```

The importer checks `INPUTS.json` and extracts only the base Alpine image, public
channel-icon payload and application logo into `inputs/runtime`. No vendor
libraries are included. It refuses an existing destination.

Obtain the matching vendor runtime from your own supported DVR. From a working
Phoenix installation, copy `/data/nexus-loader-test-v1` into
`inputs/vendor-runtime`. For example, substitute the DVR's actual address below:

```sh
mkdir -p inputs/vendor-runtime
scp -r root@DVR_ADDRESS:/data/nexus-loader-test-v1/. inputs/vendor-runtime/
```

Keep its layout intact. Native linking requires
`inputs/vendor-runtime/opt/playback-test/lib/` with `libnexus.so`, `libnxclient.so`, `libc.so.6`,
`ld-linux-armhf.so.3`, `libpthread.so.0`, `librt.so.1`, `libdl.so.2` and `libm.so.6`,
plus the matching dependency libraries. The ABI is ARMv7 hard-float, vendor glibc
2.18 with 32-bit time. Alpine musl libraries cannot replace these link inputs.
The Windows installer harvests target dependencies during installation; it does
not supply the vendor runtime needed for a development build.

## Test and compile

Disk-root tests exercise first boot, repeat boot, changed boot archives,
package/configuration retention and interrupted extraction/merge. They also
check early boot against the verified stock BusyBox applets. The initramfs
provides sha1sum, not sha256sum; package signatures remain SHA-256 based.
Run the complete suite on Linux: existing Wi-Fi tests use PCI filenames with
colons. Git Bash can run the disk-root transaction tests on Windows.

Hardware acceptance should check XFS at `/` and `/mnt/recording-disk`, tmpfs at
`/run` and `/tmp`, an installed APK and app state across a normal reboot, and an
application update/rollback. Confirm PHOENIX_ROOT_READ_ONLY at init shutdown and
verify display, tuner startup and Wi-Fi file harvesting. An unplugged antenna
prevents reception but should not prevent the tuner manager or backend starting.
An incomplete `phoenix-user-system/root.preparing` must be inspected from
recovery before removing only that staging directory. Preserve root, recordings
and settings. Host tests do not prove power-loss durability on a physical HDD.

Clock recovery host tests exercise DVB TDT parsing, saved-time recovery, RTC
commands and NTP failure fallback. Before release, test a cold boot with internet
blocked, a local NTP server, aerial time after channel discovery, and RTC retention
after removing power. Rebuild the tuner manager: broadcast fallback requires the
new PID 0x14 filter. Check PID capacity again on hardware. Host tests cannot prove
that the kernel exposes a working or battery-backed RTC.

XMLTV host tests cover provider index parsing, plain/gzip validation, remote feed
selection, channel assignments, failed imports and restoration of aerial settings.
On hardware, verify Settings → EPG settings with a region from the live directory,
check the guide and an EPG recording, then test XMLTV only, aerial-only restoration,
network loss, reboot persistence and a refresh during an active recording. Mock
tests cannot establish acceptance by the target Tvheadend build. No native
recompilation is needed for the EPG importer itself; package the new frontend
modules and supervisor overlay together using the normal runtime assembly.

```sh
python3 -B tests/run-python.py
VENDOR_RUNTIME="$PWD/inputs/vendor-runtime" OUT_DIR="$PWD/dist/native" sh build/build-arm.sh
```

The aggregate build also runs the Python tests, tuner-manager hardware mocks and
player-control tests. It produces five release artifacts:

- `dist/native/tuner-manager`
- `dist/native/mkindex`
- `dist/native/phoenix-player`
- `dist/native/player-controls.so`
- `dist/native/player-status.so`
- `dist/native/player-livefile.so`

The tuner manager is a standalone program: it joins the NEXUS display server itself
and loads the vendor tuner library by name, so no vendor program is patched or used
as a host. It links against the vendor `libnexus.so`, `libnxclient.so` and glibc:

```sh
VENDOR_RUNTIME="$PWD/inputs/vendor-runtime" sh source/tuner-manager/build.sh
```

Native code addresses NEXUS settings structures through `source/player/nexus-abi.h`.
Regenerate it from a DWARF-bearing refsw binary for the target (the vendor player
ships with DWARF) when the vendor runtime changes; the build then sees any layout change:

```sh
python3 tools/nexus-abi.py --binary inputs/vendor-runtime/opt/playback-test/play --output source/player/nexus-abi.h
```

For a separate tuner-manager rebuild, the same verifier can check just that
component without requiring unrelated native outputs:

```sh
python3 -B tools/verify-arm.py --vendor-runtime inputs/vendor-runtime --dist dist/native --files tuner-manager --report dist/native/tuner-manager-verification.json
```

Component verification is not a complete native bundle receipt. Runtime assembly
still requires all five binaries and the aggregate source lock.

It checks ARM ABI, imported symbols, vendor-library exports, glibc versions,
relocation layout and absence of debug sections or local build paths. Build
receipts and LF-only checksums are generated in `dist/native`.

Native builds use `-O2`, `-g0` and source-prefix maps. Preserve the time32,
hard-float, no-libc-linking and relocation flags. Do not strip symbols needed by
the runtime loader. All target binaries must pass `tools/verify-arm.py`.
The aggregate recipe removes only the non-loadable `.comment` compiler metadata
before verification, receipts and checksums. Keep dynamic symbols and relocation
tables; do not substitute a blanket symbol-strip step.

## Assemble the runtime

```sh
python3 -B tools/package-clean-boot.py --rootfs inputs/runtime/base-rootfs.tar.gz --icons inputs/runtime/channel-icons.tar.gz --logo inputs/runtime/phoenix.png --dist dist/native --output dist/runtime
```

This creates `dist/runtime/` and `dist/runtime.tar.gz`. It includes the current
application code, boot overlay, preparation tools, base image and icons. It
verifies native build receipts, public dependency hashes and the locked base
root account. It does not install anything or include vendor libraries,
passwords, keys, user preferences or recordings. Do not distribute any prepared
private device image.

To use this runtime with the Windows setup source, replace that project's
imported `inputs/runtime/usb-payload/phoenix/clean-boot-package.tar.gz` with
`dist/runtime.tar.gz`. Update only the matching runtime-package hash in its
`BASELINE.json`, then remove its generated `runtime/` source directory and export
the new package using `tools/runtime-source.py --archive inputs/runtime/usb-payload/phoenix/clean-boot-package.tar.gz --output runtime`.
Run its payload builder, executable build and release packaging checks as
described in its `BUILDING.md`. A firmware or base-image change needs separate
compatibility review; do not bypass input hashes or reuse stale source overlays.

## Optional public dependency rebuild

The imported base image is the normal build input. To rebuild it independently,
download the pinned public inputs:

```sh
python3 -B tools/download-public-inputs.py --output inputs/downloads
python3 -B tools/download-channel-icons.py --cache inputs/downloads --output inputs/channel-icons.tar.gz
```

Run `build/build-rootfs.sh` as root inside an **Alpine ARMv7** build VM or
container, with `apk-tools`, Python and CA certificates installed. An ARMv7 host
or an ARMv7 container with QEMU user emulation is required; the script rejects
other architectures. Mount this source and the input/output directories there:

```sh
mkdir -p dist/base
sh build/build-rootfs.sh inputs/downloads/alpine-minirootfs-3.24.3-armv7.tar.gz dist/base/base-rootfs.tar.gz
```

The script installs signed public packages and locks the distributed root
account. Repository package versions can change, so a rebuilt image is not
promised to match the imported image byte-for-byte. Review its package list,
verify it and update the corresponding hash in `INPUTS.json` deliberately before
packaging. Apply the same process to a changed icon payload.

## Build an update package

Updates replace customized application/native code and the boot script overlay
on the supported installed base. They do not replace firmware, the base Alpine
image, device credentials or persistent settings. Format 1 requires no settings
schema migration. Use the Windows installer's **Apply update** tab for delivery,
recording checks, confirmation, restart and startup verification. Existing devices
can use this path without reinstalling or preparing new USB media.

Generate your own publisher key with Windows PowerShell or PowerShell 7:

```powershell
powershell -NoProfile -File tools/new-update-signing-key.ps1 -PrivateKey ../phoenix-release-keys/private-release-key.json -PublicKey ../phoenix-release-keys/publisher-public-key.json
```

Keep the private key outside source trees and release archives. Give recipients
only the public key; they can select it explicitly in Apply update. Any publisher
can build and sign their own packages without the project's private key.

Build from an assembled runtime, including the intended `version.txt`:

```sh
python3 -B tools/package-update.py --runtime dist/runtime.tar.gz --signing-key ../phoenix-release-keys/private-release-key.json --public-key ../phoenix-release-keys/publisher-public-key.json --output dist/phoenix-update.tar.gz
```

For a deliberately unsigned build, use `--unsigned` instead of `--signing-key`.
The installer requires explicit risk acknowledgement for unsigned packages;
invalid signatures are rejected. Both modes retain checksum, path, compatibility,
free-space and recording checks. Signing and verification operate offline.

The updater verifies atomic directory exchange on the target filesystem before
staging. It retains the previous core and snapshots settings after clean service
shutdown. Staging and activation workers run independently of the PC from RAM.
The box must restart; the boot USB stays connected. Startup confirmation requires
the new version, UI, Tvheadend, display and tuner manager. The GUI can reconnect
or roll back the retained core while SSH remains available. Early boot hangs and
loss of network still need recovery; this is not an automatic bootloader fallback.

## Export source archives

```sh
python3 -B tools/package-source.py --output dist/phoenix-dvr-source.zip --installer dist/phoenix-setup.zip
```

The source ZIP contains text source and build instructions, with normalized
archive metadata and `SHA256SUMS`. It excludes runtime inputs, generated files,
local instructions, reports and images. Device scripts use UTF-8/LF; checksum
files use ASCII/LF without a byte-order mark.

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

## Release filenames

Release archive names use phoenix-dvr-YYYY-MM-DD-buildNN, with no preview label.
The base .zip is the complete Windows installer and USB payload. The
-windows-source.zip and -development.zip are byte-identical Windows source
exports; -source.zip is the separate DVR source export. Signed updates use
phoenix-update-YYYY-MM-DD-buildNN.tar.gz. Publish filename-specific SHA-256
sidecars for every archive. Release/version metadata must identify the same build.
