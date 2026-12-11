# Build 39 storage compatibility port

Whole-disk XFS support accepts /dev/sda or /dev/sda1, rejects ambiguous targets, and carries the selected node through preparation, activation, boot and persistent settings. Existing partition-based installations default to sda1.

Explicit firmware compatibility approval and operator configuration remain required. Existing DHCP and Ethernet retry support is retained. Local unattended credentials and fixed operator keys are excluded.

Hardware boot and persistence, release rebuilding, and checksum validation remain pending. Reliable USB boot entry and automatic firmware selection remain unresolved.
