# Build 40 — Optional persistent USB boot

Based on the Build 39 Auto USB installer; inner runtime remains Build 36. The exact STARTUP hook was hardware-tested on BOLT 1.29.2685, BCM97252SSV, firmware 3.7.12261, kernel/root 0/0.

## Validated on hardware
- Warm and cold boot with USB present: PhoenixDVR.
- Warm and cold boot without USB: original firmware.
- USB present with nested boot script missing: original firmware.
- No bootloader binary modification or additional firmware flashing.

## Package
PhoenixDVR-build40-optional-dualboot.zip
SHA-256: 615501ecd87ddf425e39afe6b61d46264e3188d621a13c078dd1bfde916c96f4

The distribution includes an offline Python 3.10+ command planner, environment backup, device identity and slot checks, local USB script integrity checks, and explicit restoration verification. Nine automated tests passed for the packaged helper. The package itself still requires hardware validation.

## Optional configuration
Existing working installations do not require reinstallation. Preserve the working USB. Capture the complete bootloader environment before making changes. Enable only after successful manual HDD boot testing and only when the original STARTUP is absent. Keep UART connected for recovery.

```text
setenv -p STARTUP "waitusb -t=3 -d='USB Disk unit 0' && batch -fatfs usbdisk0:/PHOENIX/phoenix-boot/boot.txt"
```

Verify readback and test both warm and cold boot paths, then temporarily rename the nested script and test fallback. Restore its name afterwards.

For a known absent original STARTUP only:
```text
unsetenv STARTUP
reboot
```

Never delete a different pre-existing STARTUP. Keep environment backups private.

## Limitations
The helper does not communicate with UART directly. The Windows installer executable and source are not part of this package. The receipt hash is a local integrity check, not a runtime signature check. Future firmware compatibility, corrupted executable scripts and operating-system hangs are not covered by the verified fallback behavior.

The distribution ZIP is a separate release asset, not included in this source documentation commit.
