# Changelog

All notable changes to xonpy. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and versions follow [Semantic Versioning](https://semver.org/).

## [0.1.2] - unreleased

### Fixed
- **Closing during a reconnect could leave the headset connected to nobody** (BlueZ). `close()`
  (and so SIGTERM) cancelled the reconnect and disconnected the client at once; bleak's clean-up,
  which sends the Disconnect that cancels BlueZ's pending Connect, then failed on a closed D-Bus
  connection. When the headset advertised again, bluetoothd completed the Connect on its own: the
  headset was connected, unused and no longer advertising, and the next run reported "X.on not
  found". `close()` now waits for the cancelled reconnect to unwind before disconnecting.

## [0.1.1] - 2026-12-06

Fixes for problems found in bench tests on a Raspberry Pi 5 (BlueZ 5.82, bleak 3.1.0, headset
firmware 33030501). The API is unchanged; new fields and options are additions.

### Fixed
- **Every notification was delivered twice after a reconnect.** The old `BleakClient` was never
  disconnected. Since bleak 3.0 a client that lost its link keeps its D-Bus connection until
  `disconnect()` is called, and BlueZ re-enables its notifications when the headset reconnects.
  The old client is now released before a new one connects, and two identical consecutive
  notifications (which cannot both be real, since the counter moves) are dropped and counted.
- **Reconnecting could take 45 s.** Attempts backed off from 1 to 30 s, and each failure started
  a new 15-s scan. Attempts now come every `reconnect_delay` seconds (default 1), with the device
  found by the first scan. A new scan happens when the Bluetooth stack has forgotten the device
  (BlueZ removes it about 30 s after it was last seen), or after three failed attempts; it always
  looks for the same address, so a reconnect never moves to another X.on in range. The device
  information is not read again on reconnect.
- **A restart of the headset's counter was counted as lost samples** (thousands at a time when
  the old counter was above 32768). The 16-bit counter wraps every 262 s at 250 Hz, so its step
  cannot tell a restart from a gap. Continuity now uses the trailer's `time_ms` as well: it goes
  down only when the headset starts a new session, and it gives the number of counter wraps
  during an outage. Continuity is kept across reconnects, so the samples missed during an outage
  are counted.
- **Samples were dropped silently** when notifications could not be decoded (truncated, for
  example by a small BLE MTU) or held records this version does not decode (the 24-bit records
  `0x91`–`0x93`, which the headset sends when another app left it in that mode). Both now raise
  warnings through `on_event` and the `xonpy` logger, as does a stream that yields no sample.
- A link drop during a reconnect started a second reconnect loop alongside the first.
- **`xonpy lsl` stopped with SIGTERM (as systemd does) left the headset connected.** Python exited
  without the stop sequence, BlueZ kept the link, and a connected X.on does not advertise, so the
  next run could not find it. SIGTERM now stops like Ctrl-C: notifications off, mode `00`,
  disconnect.
- **A start could stream nothing, silently.** With the rate left at 500 Hz (by another app or a
  24-bit session), writing Recording Options `00` without the rate leaves 500 Hz, and the headset
  then sends no notification at all. `start(configure=False)` now refuses a rate that 16-bit
  cannot stream, and a warning reports a start followed by no notification within
  `start_timeout` seconds (default 2).
- `import xonpy.protocol` needed bleak. Package names are now imported on first use: the
  protocol module needs only the standard library, and the replay works without bleak.
- `ReplaySource` reported a high-pass of 0. It now reads it from the recording.

### Added
- **A reconnect resumes the running session when it can.** After a drop the headset keeps
  recording: if Recording Mode and the settings read back as before, xonpy only enables the
  notifications. The sample counter continues, so the samples lost during the outage are counted
  exactly and the counter does not restart. A full start is run when the mode reads `00` (after a
  power cycle), when the first notification does not continue the session, or when nothing
  arrives within `start_timeout`.
- `Chunk.restart` and `Chunk.anomalies`.
- `XonClient(reconnect_delay=..., start_timeout=...)`, and an "outage" event after "reconnected".
- `counters` on every source (duplicates, undecodable notifications, unknown records).
- `xonpy.protocol.Continuity`, the counter and time logic. `SeqTracker` is kept.
- `ReplaySource(speed=0)` plays as fast as possible.
- `xonpy.__version__`.
- Tests on short bench recordings (headset on a table, identifiers removed).

### Changed
- **Without an address, xonpy no longer takes the first X.on it finds.** It scans for a few seconds
  and refuses to choose when more than one X.on is in range (another headset, an emulator),
  listing them; choose one with `--address`.

## [0.1.0] - 2026-10-24

First release, by the original author.
