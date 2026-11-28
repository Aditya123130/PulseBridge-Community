# Community physical validation checklist

The archived 2026-11-05 ESP32/Raspberry Pi run supports functional Protocol3
operation; see docs/HARDWARE_VALIDATION.md. It does not validate this new local
candidate or qualify power-clean performance. Historical evidence is preserved.

- [ ] Record exact host, board profile, firmware/source hashes, toolchain and OS.
- [ ] Compile the actual canonical sketch for each claimed physical target.
- [ ] Flash using the correct USB/CDC settings and record the resulting binary hash.
- [ ] Check data cable, serial ownership, permissions, supply and thermal state.
- [ ] Validate nonce, request ID, boot/profile identity and CRC on physical input.
- [ ] Exercise unplug/replug, reset, stale/duplicate/corrupt packets and timeouts.
- [ ] Verify stopped/disconnected runs cannot report fabricated data or success.
- [ ] Record output/trace drops, queue pressure and shutdown completion.
- [ ] Run repeated controlled profile comparisons; keep warmup and loss visible.
- [ ] Execute planned 1-hour, 8-hour and 24-hour runs only on appropriate hardware.
- [ ] Preserve raw data, health records, exact commands and SHA256 manifests.

Software shims and PTYs do not establish physical USB timing, target RAM,
watchdog behavior or power-loss durability. Mark unperformed checks pending.
