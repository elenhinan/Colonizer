# Colonizer TODO

## Raspberry Pi / Docker Installation

- [ ] **NTP time synchronization on Raspberry Pi host:** Ensure the Raspberry Pi host OS runs `chrony` (or `systemd-timesyncd`) pointed at the lab/hospital NTP server so the shared kernel clock stays synchronized for Docker containers and EU GMP Annex 11 audit trail timestamps. Decide whether host NTP stays managed at the OS level (with Colonizer reading kernel sync status via `adjtimex` and testing drift via **Settings → Time / NTP**) or whether a dedicated `chrony` container (`CAP_SYS_TIME`, with host NTP disabled) should manage it instead.
