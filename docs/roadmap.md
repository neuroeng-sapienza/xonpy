# xonpy roadmap

**Status: current plan** (2026-12-06). Base: xonpy 0.1.0, and bench tests on a Raspberry Pi 5
(BlueZ 5.82, bleak 3.1.0, headset firmware `33030501`).

## 0. Decisions

| # | Decision | Status |
|---|---|---|
| D1 | **Home:** this repository is a fork of `coreos-xx/xonpy`, kept in the `neuroeng-sapienza` organisation, so that more than one person can merge | Decided |
| D2 | **A small 0.1.1 first**: the link fixes that are logic only, tested on recordings, run on a headset before release. The restructuring comes in 0.2 | Decided; 0.1.1 merged (pull request #9) |
| D3 | **Split the client into a session (pure logic) and transports in 0.2.** The split tests xonpy's own state machine (start sequence, retries, liveness, restarts) without Bluetooth; it does not test the Bluetooth stack, which needs hardware | Proposed |
| D4 | Build backend: `uv_build`, flat layout kept (`module-root = ""`); `tests/`, `docs/`, `vectors/` in the sdist through `source-include` | Proposed |
| D5 | Default sample format: 16-bit until a long 24-bit run has been checked; 24-bit by option. Note: the vendor's PC app runs the headset in 24-bit with the extra value (options `03`), and a 2-h 24-bit run was lossless | Proposed |
| D6 | Timestamps from the sample counter (not from `time_ms`, not from arrival time) once checked on recordings lasting hours (done: 8 h in 16-bit, 2 h in 24-bit); arrival time stays an option | Proposed |
| D7 | Python 3.11–3.15 (3.10 is end-of-life since October 2026) | Proposed |
| D8 | **PyPI name:** first contact the original author; publish as `xonpy` only with consent or after a reasonable wait, with clear attribution. Not needed before 0.3 | Proposed |
| D9 | Test vectors only from recordings of the headset on a table, cut short, identifiers removed (§8) | Decided |
| D10 | What only a real headset can answer is measured while one is available (§11) | Decided; partly done |

Open questions for the maintainers are in §12.

## 1. Goals

- **A dependable open driver for the X.on** on Linux, Windows and macOS: EEG in µV with correct
  timing, the headset's state (battery, RSSI, impedance), robust reconnects, and **no silent
  data loss**.
- **The readable public reference for the protocol:** `docs/protocol.md` plus test vectors, which
  other implementations test against.
- **Easy for students to start with:** a short install (once uv or pipx is there), a first
  recording quickly, honest docs about what is verified and what is not.

**Non-goals:**
- Medical or safety-relevant use.
- Signal processing beyond units and timing (filters, artifact rejection). The GUI's display
  filters stay display-only.
- Embedded implementations (C, C++, ESP32): they live elsewhere and share the vectors (§10). The
  README's "ESP32 / Arduino library" item is dropped.
- Replacing the vendor's apps.

## 2. Users

| User | Typical setup | What they need from xonpy |
|---|---|---|
| **Students** (theses, course projects) | Their own laptop, Windows or macOS more often than Linux, little Python | A short install; a GUI to check contacts; recording to a file; data in MNE or NumPy; docs on units, timing, privacy and pitfalls; a clear message when something is wrong |
| **Researchers with LSL pipelines** | LabRecorder, OpenViBE, MNE-LSL, BCI2000's LSL source | Correct stream metadata; good timestamps; a status stream; gaps that are visible |
| **Headless acquisition units** (e.g. a Raspberry Pi under systemd) | Linux, no screen, long sessions | Start without the headset and wait for it; fast reconnects; status, events and impedance over LSL; a mode switch without restarting; a pinned, offline install |
| **Protocol developers** (other implementations: a C++ core, an ESP32 emulator of the headset, future ports) | Any | The protocol reference, vectors with expected outputs, the raw recorder, the snoop parser |

## 3. Where things stand

**0.1.0 works:**
- the BLE start sequence;
- 16-bit EEG at 125 and 250 Hz, two LSL streams (EEG, accelerometer);
- replay, GUI, raw recorder.
- **On a Pi 5's built-in Bluetooth: no sample lost** to a counter gap while connected, over more
  than 9 million samples, including one run of 8 h 20 min.
- **Cost:** 1.3–1.8 % of one core and 45 MB of RSS.

**Problems found by the bench tests.** The ones marked *upstream* exist in the original 0.1.0:

| Id | Problem | Release |
|---|---|---|
| B1 | After a reconnect every notification arrives twice. The old `BleakClient` is never disconnected; since bleak 3.0 it keeps its D-Bus connection, and BlueZ re-enables its notifications on reconnect *(upstream)* | 0.1.1 |
| B2 | Reconnect backoff 1→30 s plus a 15-s scan after each failure: one attempt every 45 s after a long outage *(upstream)* | 0.1.1 |
| B3 | A counter restart after a reconnect is counted as lost samples *(upstream)* | 0.1.1 |
| B4 | A dead link is detected only by the headset's 4-s supervision timeout | 0.2 (stall signal) |
| B5 | A link drop during a reconnect starts a second reconnect loop *(upstream)* | 0.1.1 |
| B6 | A start can stream nothing, silently: with the rate left at 500 Hz, writing options `00` without the rate gives no notification at all *(upstream)* | 0.1.1 |
| G1 | Records `91`/`92`/`93` (24-bit modes) are dropped as "unknown", and so are notifications that do not parse: **0 samples, silently**. Observed, not hypothetical: the vendor's PC app leaves the headset in options `03` *(upstream)* | 0.1.1 (warnings), 0.3b (decoding) |
| G2 | No 500 Hz (needs 24-bit) | 0.3b |
| G3 | Impedance not decoded (kΩ = raw / 10) | 0.3a |
| G4 | LSL timestamps are arrival times (jitter up to 43 ms) | 0.3b |
| G5 | Battery and RSSI are not published | 0.3a |
| G6 | No choice of Bluetooth adapter; no selection by serial | 0.3a |
| G7 | `xonpy.protocol` cannot be imported without bleak *(upstream)* | 0.1.1 |
| G8 | `ReplaySource` reports high-pass 0 *(upstream)* | 0.1.1 |
| G9 | `xon_record.py`: inaudible bells over SSH, needs a TTY, no reconnect, short touch windows | 0.4 |
| G10 | `protocol.md` out of date on many points (§10) *(upstream)* | 0.2 |

**Protocol facts established from the recordings** (they change the design):
- **Restarts.**
  - The u16 counter wraps every 262 s at 250 Hz, so a step taken modulo 2¹⁶ cannot tell a
    restart from a gap. 0.1.0 counted the restart 48 872 → 1 as 16 664 lost samples.
  - **`time_ms` (u32) goes down at every restart and never otherwise:** seven restarts, about
    100 000 notifications.
  - Δ`time_ms` / period equals the counter advance across every carry-over gap.
- **Carry-over.** After a reconnect, 1–2 notifications of the running session arrive before the
  start sequence restarts it. After a power cycle there is none.
  - **A foreign session can carry over:** after the vendor's PC app, the first notification was a
    `93` record. It arrived after xonpy had written its settings: settings writes do not change a
    running stream.
- **A repeated counter** `[1, 1, 2, 3, 4, 5]` follows two of the six restarts that came after a
  carry-over. The first record is a real, distinct sample.
- **`time_ms` is not the sampling clock.**
  - It gains 27–28.5 ppm on the sample count, and steps by 23 or 25 instead of 24 in about 2 % of
    notifications.
  - The sampling clock was 4–13 ppm from the host's.
  - Envelope fits shorter than about 5 minutes err by as much as the drift.
- **The trailer's second u32 is the send time of the previous notification**, on the `time_ms`
  base, or 0: 0 when that send has not happened yet, for the rest of a session after a resume,
  and for good after 30–40 minutes.
- **An invalid rate is refused** with ATT error 0x0E, and the rate then reads back 125.
  - 500 Hz needs options bit 0 written first.
  - A refused gain or high-pass keeps its previous value.
- **In impedance mode, sample notifications continue at the full rate.** The `a0` records come in
  addition, every 0.5–1 s.
- **On BlueZ a disconnect takes about 2 s** (BlueZ defers it with a 2-s timer): an active
  disconnect cannot beat the 4-s supervision timeout.
- **The 24-bit scale at gain 8 is exact:** the 16-bit value is the 24-bit value divided by 8,
  rounded down and clipped, in all of 13 986 values compared.
- **After a drop the headset keeps recording.** Recording Mode still reads `01` and the settings
  are unchanged; enabling notifications without writing the mode resumes the stream with the
  counter and `time_ms` continuing (3 of 3 repetitions). The loss is then exact from the counter.
- **Options `00` written while the rate holds 500 Hz:** the mode write is accepted, then no
  notification arrives at all.
- **The trailer's last byte is a charge and battery status:** 4 charging, 3 normal, 2 low, 1
  critical. On the charger the battery field reads the charger's voltage.
- **Long runs on a table were lossless:** 8 h 20 min in 16-bit until the battery ran out (7.5
  million samples), and 2 h in 24-bit (214-byte notifications, longest gap 90 ms). The sampling
  clock was −5.0 to −6.5 ppm from the host's; `time_ms` gained 25.9–27.6 ppm on the counter.

## 4. Target architecture (0.2)

```
protocol    stdlib only: UUIDs, settings, parse and encode of every record (90-93, a0, b0)
continuity  counter + time_ms: lost samples, restarts, duplicates, wraps, anomalies   (0.1.1)
clock       sample index -> host/LSL clock (drift and offset)                          (0.3b)
session     state machine: start, settings checks, liveness, reconnect, carry-over (no BLE)
transports  bleak (BLE) | replay (recordings, events included) | fake (tests, scripted faults)
outputs     Chunk API and callbacks | LSL (EEG, accel, status, events, impedance) | recorder | GUI
```

- **The public API stays:** `XonClient`, `ReplaySource`, `Chunk`, `stream()`, and the
  callbacks. `XonClient.ble` stays, as a property of the BLE transport (the tools use it).
- **Already in 0.1.1:**
  - `Chunk.restart` and `Chunk.anomalies`;
  - `counters`;
  - `reconnect_delay`.
  - `on_packet` sees every notification, duplicates included, so raw recorders keep the
    evidence; chunks never contain a duplicate.
- **Planned additions:**
  - `Chunk.timestamps` (a monotonic host clock, converted to the LSL clock in the outlet);
  - `Chunk.extra` (the extra 24-bit value, named after its options bit until its meaning is
    known);
  - `set_mode()`, `on_status`, `on_impedance`;
  - `XonClient(bits=16|24, extra=False, adapter=None, serial=None)`.
- **Raw values become int32 in 0.2** (`Chunk.aux`, `Sample.ch`), before 24-bit arrives.
- bleak is imported only by the BLE transport (already in 0.1.1).

## 5. Milestones

### 0.1.1: bench-test fixes (merged)

- **B1:** release the old client before connecting. **The duplicate guard:** identical
  consecutive notifications are dropped and counted.
- **B2:** attempt every `reconnect_delay` s (default 1) with the known device. Scan only when the
  stack has forgotten it; do not re-read the device information.
- **B3:** continuity from the counter and `time_ms`, kept across reconnects.
  - **Rule:** a restart when `time_ms` goes down, or when the counter advance disagrees with
    Δ`time_ms` / period (modulo 2¹⁶). Otherwise lost = counter step − 1, with wraps from
    Δ`time_ms`.
  - A step of 0 is an anomaly; so is a trailer mismatch.
- **B5:** no second reconnect loop.
- **Resume on reconnect:** when Recording Mode and the settings read back as before, enable
  notifications only. A full start after a power cycle (mode `00`), when the first notification
  does not continue the session, or when nothing arrives.
- **B6:** `configure=False` refuses a rate that 16-bit cannot stream; a start followed by no
  notification within `start_timeout` raises a warning.
- **G1, part one:** warnings for undecodable notifications, unknown records, and a stream with no
  sample.
- **G7:** lazy imports. **G8:** replay reads the high-pass; `speed=0`.
- **Rescan** when the Bluetooth stack forgets the headset (BlueZ does after about 30 s), always for
  the same address.
- **SIGTERM** stops like Ctrl-C (notifications off, mode `00`, disconnect); without an address,
  xonpy refuses to choose when more than one X.on is in range.
- **Tests:** 47, without Bluetooth. They use:
  - a fake bleak for the reconnect logic;
  - synthetic packets for continuity;
  - three short bench recordings.
- **Checked:**
  - on a headset, walking away for 159 s: the reconnect resumed the session and counted the loss
    exactly; a power cycle restarted it; no duplicates;
  - a long run gives no false loss (on replay: 8 h, 7.5 million samples).

### 0.2: the robust link

- **The seam (D3):** session and transports, the current behaviour kept.
- **B4, liveness:** a `stalled` event and status flag after 200 ms without a notification, in
  every mode. **No active disconnect by default.**
  - Revisit after the stall measurement (§11).
  - Faster dead-link detection needs a shorter supervision timeout: connection parameters,
    outside bleak, root on Linux.
- **Carry-over and restarts:**
  - nothing is published before the first notification is known to belong to our session, so a
    foreign session is never scaled with our settings (0.1.1 notices it one notification late);
  - after a power cycle, the restart is reported with the host-time gap and "loss unknown".
- **Start without the headset:** `xonpy lsl` waits for it (and creates its outlets) instead of
  exiting.
- **G10:** `protocol.md` brought up to date, including a "link behaviour" section for emulator
  authors (advertising, MTU, parameter update, carry-over).
- README "What is verified" corrected:
  - alpha reactivity not confirmed;
  - accelerometer about 0.93 g at rest;
  - channel order confirmed by a touch test;
  - impedance decoded.
- **Upstream links:** README and `pyproject.toml` URLs point at this fork; a "Relation to
  upstream" paragraph in the README (§6).
- **Test vectors v1 (§8),** with the masking tool.
- **CI on Linux, Windows and macOS** (without Bluetooth).
- **Done when:**
  - the session tests cover scripted outages, stale subscriptions, refused settings (ATT 0x0E),
    silence and the foreign session;
  - the vectors pass;
  - checked on a headset or the emulator.

### 0.3a: state and control (what a headless unit needs)

- **G5:** LSL `Status` stream (about 1 Hz: battery V, RSSI, link up, stalled, lost samples,
  restarts) and `Events` stream (string markers); `on_status`.
- **G3, impedance:**
  - kΩ = raw / 10, order Gnd, Ref, F3 … P4, then a 10th value (probably AUX);
  - 32767 = open; the first record after the start is "not ready";
  - `on_impedance`; `xonpy impedance` (a live table); an irregular-rate LSL stream.
  - The EEG stream is marked or paused while the 10-Hz test signal is on.
  - The first sample has status 1, then blocks of 125 samples cycle 2, 3, 4.
- **`set_mode()`** on a live connection (impedance check, then EEG, without restarting the
  process).
- **G6:** `serial=` to pick a headset on every OS; `adapter=` on Linux (bleak 3.x:
  `bluez={"adapter": …}`).
- **Optional gap filling:** NaN rows of known length, for consumers that ignore timestamps.
- **A systemd example:** readiness, exit codes, logging, D-Bus access for a service user.
- **First Bluetooth test on Windows and macOS** (§7). Settings checked before writing (gain 1, 2,
  4, 8; high-pass 0.1, 0.5, 1.0; rate 125, 250, 500 with 24-bit).
- **Firmware check:** a warning when the version is not listed as tested.
- **Done when:** a headless unit runs for hours with status, events and impedance over LSL,
  survives headset power cycles, and switches mode without restarting.

### 0.3b: formats and timing

- **G1, 24-bit and records 91/92/93:**
  - 24-bit LSB = resolution / gain / 8 (exact at gain 8; other gains checked on the bench, §11);
  - the extra i24 published raw as `extra`, labelled unverified;
  - saturation flags for 24-bit.
- **G2, 500 Hz:** only with 24-bit. The stream check (samples per notification, Δ`time_ms`) is a
  second line of defence for `configure=False`.
- **G4, timestamps from the sample counter (D6):**
  - device time = unwrapped sample index × nominal period, mapped to the LSL clock by a
    lower-envelope fit over at least 5 minutes;
  - the mapping's slew is limited, and timestamps never go backwards;
  - offset only during the first minutes;
  - re-anchored after a restart, with the drift estimate kept.
- PyPI release (D8).
- **Done when:** a recording of at least 2 h gives timestamps within a stated tolerance of the
  host's best-case envelope, in 16 and 24 bits.

### 0.4: the release for students

- **G9, `xonpy record`** (inside the package; `tools/xon_record.py` stays as a wrapper).
  - **Prompts:**
    - terminal text and an optional bell;
    - optional speech on the machine where it runs;
    - or a protocol runner on the operator's laptop that sends markers over LSL.
  - A timed mode needs no TTY; reconnects; 6-s touch windows.
- **`xonpy gui`** under `[gui]`, with impedance in kΩ and a status bar.
- **`xonpy mask-ids`:** removes serials and addresses (text and hex), host names and paths from
  recordings, and rebases time. It does **not** anonymise EEG, which stays personal data.
- **Export:** `xonpy.to_mne(recording)` (`[mne]`), NumPy and CSV.
- **The documentation in §9.**
- **Done when:** a student does a first run on Windows and one on macOS, from the docs alone,
  with a headset or the emulator.

### 1.0: stable

- The API frozen, with deprecation warnings for one minor release before removals.
- Tested on Linux, Windows and macOS against the emulator and a real headset.
- At least one firmware version documented end to end.

## 6. Package, distribution and upstream

- **Relation to upstream.** xonpy was written by `coreos-xx` (0.1.0, MIT). This fork fixes and
  extends it.
  - Fixes that apply to 0.1.0 are reported upstream in **one** issue, once they are merged here,
    with links and the offer of a pull request.
  - The licence keeps the original copyright; new work is added under the same licence.
- **Name and PyPI:** see D8. SemVer, 0.x until 1.0; `CHANGELOG.md`.
- **Backend:** `uv_build` (D4). `uv.lock` committed for development; the library's dependencies
  stay ranges.
- **Dependencies:**
  - core: `numpy`, and `bleak>=3.1,<4` (only 3.1 has met a headset);
  - extras: `lsl` (`pylsl`), `gui` (`pyqtgraph`, `PyQt6`, `qasync`), `mne`, `dev` (`pytest`,
    `ruff`, `hypothesis`).
  - Every direct dependency gets a tested lower bound before a lowest-versions CI job.
  - Pass `bluez={"use_start_notify": True}` explicitly, or evaluate AcquireNotify (one exclusive
    descriptor that fails loudly when a stale session holds it).
- **Install paths:**
  - `uv tool install "xonpy[lsl]"` (or `pipx`), for the CLI;
  - `uv add xonpy`, for code.
  - Until PyPI: `uv pip install git+https://github.com/neuroeng-sapienza/xonpy@v0.1.1`.
- **Offline, pinned installs** (headless units):
  - a wheel directory with the whole dependency closure for the target platform, plus liblsl;
  - pylsl ships liblsl for Windows, macOS and Linux x86_64 only, so Linux aarch64 (Raspberry Pi)
    and Windows on ARM need it built or packaged.
  - A recipe in the docs.

## 7. Compatibility

| Platform | Status | Known points |
|---|---|---|
| Linux (BlueZ ≥ 5.55) | **Tested:** Ubuntu 24.04, Pi OS on a Pi 5 | B1 depends on bleak ≥ 3.0 with BlueZ. Adapter choice only here. The Pi has LE 1M only |
| Windows 10/11 (WinRT) | Untested with Bluetooth | Windows keeps a pending connection by itself. The vendor's PC app runs here |
| macOS (CoreBluetooth) | Untested with Bluetooth (unit tests pass) | Addresses are per-host identifiers: select by serial. The terminal or IDE needs the Bluetooth permission |
| Python | 3.11–3.15 (D7) | Tests pass on 3.13 and 3.15 |
| liblsl | pylsl wheels on Windows, macOS, Linux x86_64 | Build or package it on Linux aarch64 |

**The MTU risk.** Notifications are 116–232 bytes, so the ATT MTU must be at least 169 (16-bit
at 250 Hz), 187 (`91`), 217 (`92`) or 235 (`93`). The headset requests 247; what Windows and
macOS settle on is not yet measured. Since 0.1.1 a truncated notification raises a warning.

## 8. Tests, CI and test vectors

**Test layers:**
1. **Unit:**
   - parse and encode of every record, with property tests (`parse(encode(x)) == x`);
   - continuity: wrap, restart, step 0, outages longer than a wrap, `time_ms` jitter and drift;
   - clock fitting on synthetic drift and jitter.
2. **Session, on the fake transport:** scripted outages, stale subscriptions (B1), the retry
   cadence (B2), silence (B4), refused settings, the foreign session, a second drop during a
   reconnect.
3. **Replay of the vectors:** full decode against the expected outputs.
4. **LSL loopback:** skipped where multicast is blocked.
5. **Hardware in the loop** (manual, marker `hil`, `--hil-target emulator|headset`):
   - formats × rates × gains;
   - forced disconnects (fault injection on the emulator; power cycles with a headset);
   - stalls;
   - a battery report.

   **The emulator must model what the vectors show:** two clocks, the carry-over, the restart,
   refused settings, sample notifications in impedance mode. Otherwise xonpy would pass against
   it and fail against the headset.

**Test vectors** (`vectors/` at the root, usable without the Python tests):
- **Sources:** recordings with the headset on a table.

  | Vector | Covers |
  |---|---|
  | One cut per options value 0–3 | records `90`, `91`, `92`, `93` |
  | 500 Hz | 24-bit at 83.3 notifications/s |
  | 125 Hz at power-on settings | 4 samples per notification |
  | Counter wrap | 65535 → 0 inside a notification |
  | Reconnect with a stale subscription | duplicates, carry-over, restart, the repeated counter |
  | Reconnect with the fix | carry-over, then restart |
  | Refused writes | ATT 0x0E events |
  | **Trailer-only series** of some minutes | the two clocks |
  | Impedance | the ten real `a0` records already in `tests/data/` (all open), plus synthetic ones with known values |

- **Masking, by a tool with a self-test.** After masking, it searches for:
  - the serial as text and as hex;
  - the address in every spelling;
  - the host name and the paths.

  It also rebases `t` to zero, and uses the same placeholder serial as the emulator.
- **Expected outputs:**
  - **raw integers**, with the scale factors stated separately, and tolerances for derived times;
  - one CSV row per sample;
  - a JSON summary of lost samples, restarts, duplicates and anomalies, whose rules are written in
    `protocol.md` first.
- **Independent anchors, so the oracle is not only xonpy's own reading:**
  - one notification per format decoded byte by byte by hand in `vectors/README.md`;
  - the cross-run identity "16-bit = 24-bit ÷ 8" (options `02` against `03`; between `00` and
    `01` the start transient does not repeat);
  - agreement with an independent parser.
- `vectors/README.md` gives the provenance of each vector (recording, row range, what was
  masked) and its sha256.

**CI** (GitHub Actions):
- a matrix of Ubuntu, Windows and macOS × Python 3.11 and 3.15;
- `ruff`;
- a job with no bleak;
- a lowest-versions job on the oldest Python;
- building the wheel and the sdist.

**Release checklist:** the HIL scenarios with a headset on at least one OS, and with the emulator
on each OS.

## 9. Documentation for students

English, Markdown in the repository.
- **README:** what it is and is not (unofficial, not a medical device); a few commands per OS to
  a first stream; the relation to upstream. Absolute links, so they work on PyPI.
- **`docs/getting-started.md`:**
  - preparing the headset (wet electrodes, saline, the ear clip, closing the phone app);
  - installing (uv or pipx first; liblsl where needed);
  - `scan`, `info`, `impedance`, `gui`, `record`.
  - **Privacy on the air and on the network:** the Bluetooth link is unencrypted; LSL streams are
    visible on the local network and carry the headset's serial in their names unless an alias is
    chosen (§12).
- **`docs/concepts.md`:**
  - the montage (a figure);
  - units, gain, high-pass, 16 and 24 bits, rates;
  - saturation;
  - lost samples, restarts and anomalies;
  - why timestamps come from the sample counter;
  - clock drift.
- **`docs/recording-format.md`:** the raw CSV (`t,kind,data`) and its `.json`; replay; sharing
  safely.
  - **EEG of a person is personal data:** consent; `mask-ids` removes identifiers but does not
    anonymise.
- **`docs/troubleshooting.md`:** by OS (Bluetooth permission on macOS, adapters on Linux, "not
  found", "no sample decoded", saturation, mains hum).
- **`docs/protocol.md`:** the reference, with how sure each statement is.
- **`examples/`:**
  - print the stream;
  - save to NumPy;
  - a live plot;
  - LSL with LabRecorder;
  - to MNE;
  - blink detection;
  - eyes closed against eyes open, with its caveat.
- **The API:** docstrings with type hints.
- **`CONTRIBUTING.md`:** captures from a table only, masked; the channel-order touch test; a
  "new firmware" issue template; style.

## 10. Other implementations

- **One protocol reference:** `docs/protocol.md`, versioned as "protocol revision N" with a
  changelog. Each statement carries a confidence level and points to a vector.
- **The vectors are the contract** between implementations.
  - C++ implementations may share a header among themselves.
  - xonpy keeps its own table.
  - All prove themselves against the same vectors.
- **A new fact found anywhere** becomes a `protocol.md` change plus a vector, in the same
  commit.
- **A C++ implementation** (a portable core with Bluetooth transports) is being written
  separately. xonpy stays pure Python; bindings are not planned.
  - **Behaviour every implementation must get right:**
    - release the old connection before reconnecting;
    - reconnect within seconds;
    - continuity from the counter **and** `time_ms` (restart, wrap, step 0, long outages, foreign
      sessions);
    - a stall signal at about 200 ms in every mode;
    - timestamps from the sample counter.
- **An ESP32-S3 emulator of the headset** is being written separately.
  - xonpy is its first client and its acceptance test (HIL).
  - It must model the facts in §3 (two clocks, carry-over, refused settings, impedance-mode
    samples).
- **The vendor's LSL app:** compare stream metadata and align where it costs nothing.
- **`protocol.md` corrections (G10):**
  - **Counter:**
    - wraps 65535 → 0;
    - carry-over of 1–2 notifications, then a restart at 1 (none after a power cycle);
    - foreign sessions carry over;
    - a step of 0 after some restarts.
  - **Trailer:**
    - `time_ms` belongs to the last sample, gains about 27 ppm on the sample count, and jitters
      by ±1 ms;
    - the second u32 is the previous notification's send time, or 0 (after a resume, and for good
      after 30–40 minutes);
    - the first `time_ms` ≈ period × last counter − 1 or − 2.
  - **Formats and settings:**
    - 125 Hz = 4 samples per notification (116 B);
    - options bits 0 and 1 and records `91`, `92`, `93`; the options read-back is the constant
      `03` (8 bytes);
    - invalid rates, gains and high-passes are refused with 0x0E;
    - 500 Hz only after options bit 0;
    - settings are volatile.
  - **Impedance:**
    - decoded, kΩ = raw / 10;
    - sample notifications continue in impedance mode;
    - status 1 on the first sample, then 2, 3, 4 in blocks of 125 samples (2 and 3 only with every
      electrode open);
    - `a0` records on notification boundaries: the first after 120 samples, then every 252, 126,
      252, 120; Gnd/Ref and the EEG channels update in alternate records.
  - **Sessions:** after a drop the headset keeps recording and a reconnect can resume without a
    mode write; options `00` while the rate holds 500 Hz gives no notification at all.
  - **Trailer status byte:** 4 charging, 3 normal, 2 low, 1 critical; on the charger the battery
    field reads the charger.
  - **Sensors:** accelerometer about 0.93 g at rest; channel order confirmed (touch test); AUX
    about 10 times smaller with options bit 1.
  - **GATT:**
    - Channel energy is 160 bytes (40 float32);
    - the high-pass 0x2904 says IEEE-11073 but the value is IEEE-754;
    - advertising every 187.5 ms plus a random delay, with Appearance, Flags and Name in that
      order, and an empty scan response.
  - **Link:** the headset requests MTU 247 at the second connection event, then DLE 251; it asks
    for 15 ms, latency 0 and a 4-s supervision timeout only when the central connects at another
    interval; LE 1M only.
  - **Not confirmed:** one central at a time.

## 11. Measurements that need a real headset

All on a table; raw logs kept.

| # | Measurement | Settles | Result |
|---|---|---|---|
| 1 | After a forced disconnect: reconnect, enable notifications, **do not** write the mode | Resume instead of restart | **Done:** the session continues (3 of 3); now in 0.1.1 |
| 2 | A stall of 1–3 s without a disconnect: are the samples delivered afterwards? Time to data with and without an active disconnect | B4's design | Pending |
| 3 | Windows and macOS with 0.1.x: negotiated MTU; options `00`, `01`, `03` arrive whole? | §7, the MTU risk | Pending |
| 4 | At least 2 h in 16-bit and 2 h in 24-bit | D5, D6, the clock design, link margin | **Done:** 8 h 20 min and 2 h, lossless (§3) |
| 5 | Gains 1, 2, 4 in 16 and 24 bits, from fresh starts (the open-input start transient repeats bit for bit) | The 24-bit scale at every gain | Inconclusive on the charger; repeat off it, inputs tied in saline |
| 6 | Options `00` written while the rate holds 500, no rate write | `configure=False` behaviour | **Done:** total silence; B6 in 0.1.1 |
| 7 | Two centrals at once; a pairing attempt | "One central at a time"; privacy notes | Pending |
| — | Impedance with known resistors on a jig | — | Not planned for now (the jig takes too long to build) |

**Still open after these:**

| Question | How to settle it |
|---|---|
| Alpha reactivity | More subjects and sessions |
| The extra i24 (AUX DC path or BIP?) | A known signal on AUX |
| 24-bit rail values | A saturated 24-bit recording |
| Accelerometer 0.93 g: scale or offset? | Six-orientation calibration on the table |
| Channel energy (40 float32) | Correlate with signals; vendor app captures |
| The 10th impedance value | AUX connected during impedance mode |
| Other firmware versions | Contributed captures (`xonpy info` + a short table recording) |

## 12. Risks, governance and open questions

**Risks:**
- **A firmware update can break the protocol.** Mitigations: the firmware check, vectors per
  firmware, contributed captures.
- **Few maintainers.** Mitigation: an organisation home (D1) and `CONTRIBUTING.md`.
- **Trademarks:** descriptive use only ("for the Brain Products X.on"); the "unofficial"
  disclaimer stays in the README and the package metadata.
- **Personal data:** shared recordings (`mask-ids` and the docs; vectors never come from a
  person), and serials broadcast in LSL names.
- **bleak's major versions:** pinned below 4; a new major is tested on a headset before the pin
  moves.

**Open questions for the maintainers:**
1. Should LSL stream names and metadata carry the serial by default, or an alias?
2. Is a dead-link detection of 4 s acceptable for headless units, with a stall signal at
   200 ms? If not, connection parameters must change.
3. Which Windows and macOS machines, and which students, make the first-run tests?
4. When to tell the vendor about the project (a courtesy note before the students' release is
   proposed).
