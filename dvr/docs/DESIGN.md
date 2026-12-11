# Runtime design

New installations can place the entire system and persistent store on internal
SATA or external USB storage. The installer records the XFS UUID, transport,
model, serial, sizes and a random installation token. Early boot searches XFS
first partitions read-only without replay, matches the token, then checks the
recorded geometry and serial before writing. Duplicate matches stop boot. The
runtime storage service and update worker verify the mounted device against the
recorded policy, independent of Linux disk letters. Legacy policies continue to
require `/dev/sda1`. The existing boot stick remains required in its boot port;
external storage uses the other USB port. BOLT enumeration, USB storage through
reboot/update/shutdown and power-loss behavior need hardware acceptance.

The Windows installer's RAM bootstrap also supports explicit replacement-drive
preparation and an optional HDMI setup display before storage selection. See its
storage and setup-display design for erase safeguards and the opt-in USB keyboard
debug shell. These features do not change installed tuner or playback behavior.

The ARM tuner manager discovers services using PAT/PMT data rather than compiled
regional channel lists. On-device band sweeps discover multiplex frequencies;
capacity checks gate playlist publication before Tvheadend discovery and mapping.
Three tuner streams serve Tvheadend while one tuner is reserved for direct live
decoding. The tuner manager is a standalone NxClient program that loads the
vendor tuner library by name; no vendor program is patched or used as its host.
Playback uses our own NxClient player (phoenix-player) for local files, the growing
live buffer and loopback HTTP; the vendor play app and its preloads remain only as a
fallback (/data/native-frontend/player containing 'vendor').
Australian and European DVB-T plans are search ranges, not preset
transmitter lists or support for other broadcast standards.

The frontend exposes Welcome, progress, retry and completion states. Settings,
Tvheadend configuration, recordings and indexes live under
`/mnt/recording-disk/phoenix-pvr`. Replacing the core must preserve this store.
HDMI defaults to 1080p50 and Chromium uses a Phoenix profile. Stock browser
resources and remote maps are copied as directory trees without special-casing
individual map files.
The home menu opens Settings, then Device info. This read-only page shows the
installed frontend's `version.txt` and the current eth0 IPv4 address, refreshed
while open. It works without the Tvheadend backend and reports missing network
connectivity clearly. Back returns through Settings to the home selection.

Settings → EPG settings lists regions from https://i.mjh.nz/au/ using only direct
child directory links. Cached choices and bundled defaults support offline
selection. The TV remote selects a region and mode without text entry. Selecting
a feed keeps the current mode; a new installation stays on aerial EPG until the
user enables XMLTV. Refresh intervals are 6, 12 or 24 hours (default 12), with a
manual refresh action. Region discovery runs daily independently of imports.

The Tvheadend supervisor owns a separate Python XMLTV worker, including shutdown
and backend restart cleanup. It uses the existing local authenticated API and
external XMLTV Unix socket, without restarting Tvheadend or interrupting tuners.
Downloads and expanded gzip responses are capped at 32 MiB; malformed/empty feeds
and entity declarations are rejected before configuration changes. It imports
only channels matched by an unambiguous, case-insensitive display name or an
explicit channel assignment. The Channel mapping page lists the downloaded feed
catalogue and supports automatic matching and exclusion. Channel names, numbers
and icons are preserved. Feed selection resets manual assignments for the region.

XMLTV has higher priority than aerial modules in supplement mode; Tvheadend
resolves overlapping programme data. XMLTV only disables all aerial EPG modules
after socket delivery succeeds, including for channels without an XMLTV match.
Previously collected guide events are not purged. Failed refreshes retain prior
guide data and retry after five minutes. A socket completion confirms delivery,
not the number of events accepted by Tvheadend. A persistent journal records
the previous module, channel and source options before changes; aerial-only mode
restores them. Supplement mode restores previous aerial module enable states even
when the selected feed is offline. Settings and status live in persistent
settings/xmltv*.json; the code overlay contains no user feed or channel choices.

Required target configuration uses presence-only dependency entries because its
contents may vary by device. Source-to-copy hashes remain verified locally.
Firmware binaries and libraries retain their reference-hash checks.

Alpine uses the writable HDD directory `phoenix-user-system/root`, outside the
replaceable application core. Early boot verifies the installation disk, seeds
this directory from the private boot archive, bind-mounts it for switch_root and
retains the whole HDD at `/mnt/recording-disk`. Only `/run` (32 MiB) and `/tmp`
(64 MiB) use tmpfs. The compressed selector copy is removed before entering
Alpine; the complete filesystem is never expanded into RAM.

Stock initramfs BusyBox 1.21.1 provides sha1sum but not sha256sum. SHA-1 is used
only to detect changed private boot archives; signed package verification still
uses SHA-256. An unchanged boot reuses the HDD root. An archive change stages a
complete seed on HDD, then refreshes packaged local boot scripts and preserved
account/SSH identity, hostname and per-device firmware policy. Installed package
files, APK database and other configuration/data remain. Packaged local script
names are reserved; distribution/kernel upgrades need separate compatibility work.

Root publication uses a synced directory rename. A complete staging seed can
resume an interrupted merge; incomplete extraction stops for recovery without
publishing a partial root. Managed path links and an unmarked existing root are
refused. Startup still harvests the device's stock Wi-Fi files before the stock
initramfs is discarded. Root and recordings share disk space without a quota.

Service stops retain the disk when it backs the live root. Core activation and
rollback request normal init shutdown. The init shutdown action stops remaining
user processes, syncs and remounts the backing XFS filesystem read-only. RAM
recovery keeps its original unmount lifecycle. Core rollback does not undo user
package changes; rollback to pre-disk-root boot code uses that older RAM mode
and leaves the HDD root intact. Initial installation refuses a leftover user root.

The signed stock kernel and vendor ARM/glibc libraries remain external
dependencies. The Windows installer preserves detected kernel/root selectors
and resolves stock-root partitions through verified GPT data. Native components
retain the vendor ABI and relocation requirements.

Provisioning prepares a candidate before activation. HDD identity, package
hashes and safe shutdown remain required. No build command writes to a DVR.
Windows updates use a separate RAM worker and an allowlisted code-only package.
The worker stages a clone beside the core, preserves the live password/SSH
identity in its boot archive, retains per-device code dependencies and leaves
`phoenix-pvr` in place. Activation checks active and imminent recordings again,
stops services, snapshots settings and atomically exchanges complete directories.
The boot path remains a complete directory across the exchange. The prior core
is retained; rollback refreshes its credentials from the current installation
and never restores an obsolete recording catalogue over newer user state.
Signed packages use a publisher RSA-3072/SHA-256 key; custom publisher keys are a
user choice. Unsigned packages require explicit approval outside the package.
Invalid signatures cannot use the unsigned fallback. Update format 1 allows no
settings-schema migrations, firmware changes or base-image replacement. Startup
confirmation is performed after reconnecting to the same SSH host identity.
The design does not claim recovery from every early boot/network failure.
Default Tvheadend access follows the runtime Ethernet IPv4 subnet, retaining
loopback and password authentication. Temporary link-local installer addresses
are never saved as LAN access. Only the marked automatic rule changes; explicit
`--allowed` networks and custom access entries remain fixed. The supervisor
updates the rule offline before launch; DHCP events update it through the API
while running, without restarting recordings.

DHCP runs independently of display startup and retries for late cable/router
availability. Time recovery restores the UTC hardware clock when exposed by the
kernel, then applies a saved last-known time as a lower bound. Saved time is
approximate: it cannot account for elapsed time while unplugged. NTP runs in
bounded attempts; settings/ntp-servers can name local servers (one per line), and
an empty file disables NTP. When NTP fails, the local tuner manager supplies DVB
TDT UTC from up to three discovered multiplexes. This requires an aerial signal,
completed channel discovery and a free streaming tuner. PID 0x14 is retained in
the manager's filtered streams. Successful sync saves time and attempts to write
the RTC; shutdown saves again. A missing/non-retaining RTC remains supported.
Tvheadend starts even with an unset clock; guide and recording schedules need
accurate time. The home screen reports an unset/approximate clock and startup
failures. Initial backend startup retries three times; native tuner initialization
retains its reboot-before-retry protection. The display server starts first, right
after the HDD data mount, and is ready when its socket appears (no fixed wait). The
UI then starts at once and shows a start-up screen until Tvheadend is RUNNING (at
most 10 minutes after boot; any key skips it), with its existing
unavailable-backend handling. Clock validity does not gate Tvheadend or its
supervisor. Time recovery records its current source in /run/phoenix-time-status
and logs attempts in /var/log/network-time.log.
Boot, RF capacity, playback and recovery changes require hardware validation;
host tests do not prove compatibility with every firmware version.

## Menu, playback and network (preview32)

- Recordings return to the menu at their end: phoenix-player gets
  PLAYER_FINISH_AT_END=1 and exits once playback sits within 2 s of the index end
  for 3 s with no progress, unless the viewer paused or the index is still growing.
- Play/OK after FF/RW returns to normal speed (both phoenix-player and the vendor
  play preload); otherwise Play/OK toggles pause.
- Menu (KEY_MENU 1073742338) or Guide while watching live TV from the live tuner
  draws the menu over the picture with translucent panels (view `overlay`). Back
  from Home or Menu again hides it; choosing a channel or recording replaces live TV
  as a channel change does; Stop ends live TV. On the pause buffer, Menu/Guide
  return to the live tuner first, because the player owns the remote there. With
  nothing playing the menu is opaque.
- Standby (Power) interrupts playback, so the live session ends: the buffer writer,
  follow indexer and the live tuner stream stop and the buffer files are removed.
- Red (KEY_RED 403) on Recordings asks before deleting; an active recording is
  stopped first (dvr/entry/stop, then dvr/entry/remove). Its resume point and
  trick-play index are removed too.
- Settings > Network configuration (network_settings.py) edits Ethernet and Wi-Fi
  addressing: DHCP or static, subnet mask, gateway and up to two DNS servers, typed
  with the number keys. /usr/local/sbin/phoenix-network validates and saves
  phoenix-pvr/settings/network.json and applies it. A static address runs the DHCP
  event script with udhcpc's variables ("bound"), so routes, DNS, SSH and
  Tvheadend's LAN rule behave as with a lease; custom DNS with DHCP replaces the
  router's. The Wi-Fi network page moved under it. The installer writes the same
  file with the same validator.
- preview33: the guide over live TV hides the menu list behind it, and Settings >
  Restart (with confirmation) ends playback and runs an init-managed reboot (data-stop
  first), as Power off does for a shutdown.

## Frontend Digest authentication recovery

The frontend resets the urllib Digest retry budget around each top-level HTTP
request while holding its existing opener lock. Authenticated error responses
(such as missing channel images or rejected settings saves) can otherwise leave
that counter set until valid later requests fail with `digest auth failed`.
The request is not replayed, and authentication failures remain bounded.


## Release review corrections (29 November 2026)

Source exports bind input receipts to an explicitly supplied final installer ZIP;
maintained upstream receipts stay unchanged. Both source import paths are release
gates. Runtime rollback now separates directory exchange from successful boot:
it records the activation boot ID and target version, waits for the expected core
and a new boot, then verifies application health before reporting success. Legacy
rollback states without boot evidence remain unconfirmed. Rebuild the EXE, helper,
runtime and signed update together to deliver this change.
