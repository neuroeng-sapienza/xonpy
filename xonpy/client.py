"""Async sources of X.on data: the BLE headset (bleak) and a recording replay.

    async with XonClient() as xon:          # scan, connect, configure, start
        async for chunk in xon.stream():    # Chunk: eeg (n, 7) uV, accel (n, 3) g, ...
            print(chunk.eeg.mean(0))

Callbacks (on_chunk, on_packet, on_event, on_disconnect) are an alternative to stream().
bleak is imported only when the headset is used, so the replay works without it.
"""
import asyncio, collections, logging, re, struct, time
from dataclasses import dataclass

from . import protocol as xp
from .data import Chunk, ChunkBuilder

log = logging.getLogger("xonpy")

RATES = (125, 250)   # what the official app offers


def _bleak():
    import bleak
    return bleak


@dataclass
class DeviceInfo:
    name: str
    address: str
    serial: str = ""
    version: str = ""            # "FW+HW Version" bytes as hex
    battery_mv: int = 0
    rssi: int = 0
    resolution_uv: float = 2.384185791015625   # "Amplifier resolutions"[0], uV/LSB at gain 1
    accel_mg: float = 15.625
    rate: int = 0
    gain: int = 0
    highpass: float = 0.0


async def scan(timeout=5.0):
    """Returns [(BLEDevice, rssi)] for advertising X.on headsets."""
    found = await _bleak().BleakScanner.discover(timeout=timeout, return_adv=True)
    return [(d, adv.rssi) for d, adv in found.values()
            if (adv.local_name or d.name or "").startswith(xp.NAME_PREFIX)]


class _Source:
    """Shared delivery: parse notifications, build chunks, feed callbacks and stream().

    on_packet sees every notification as it arrived, duplicates and undecodable ones included,
    so a raw recorder keeps the evidence. Chunks never contain a duplicated notification.
    """

    NO_SAMPLE_WARNING = 50   # notifications after start() with no decodable sample

    def __init__(self):
        self.on_chunk = None        # callable(Chunk)
        self.on_packet = None       # callable(raw bytes, Packet or None), e.g. for raw logging
        self.on_event = None        # callable(str): connection state, writes, reads, warnings
        self.on_disconnect = None   # callable(), when the link drops (before any reconnect)
        self.info = None
        self.counters = collections.Counter()   # duplicates, undecodable, unknown records, ...
        self._builder = ChunkBuilder()
        self._queues = []
        self._last_raw = None
        self._since_start = collections.Counter()
        self._lengths = collections.Counter()

    def _emit(self, text):
        log.info(text)
        if self.on_event:
            self.on_event(text)

    def _warn(self, key, text):
        """Count an anomaly; report it the 1st, 10th, 100th, ... time."""
        self.counters[key] += 1
        n = self.counters[key]
        if n == 10 ** (len(str(n)) - 1):
            text = f"warning: {text}" + (f" ({n} so far)" if n > 1 else "")
            log.warning(text)
            if self.on_event:
                self.on_event(text)

    def _set_scale(self):
        """Scales and rate from self.info. Keeps continuity across reconnects."""
        self._builder.configure(xp.uv_per_lsb(self.info.resolution_uv, self.info.gain or 1),
                                self.info.accel_mg / 1000, self.info.rate or None)

    def _started(self):
        self._since_start.clear()
        self._lengths.clear()

    def _deliver(self, data: bytes, t: float):
        """Parse one notification and hand out its chunk. Returns the chunk, or None."""
        try:
            pkt = xp.parse(data)
        except ValueError:
            pkt = None
        if self.on_packet:
            self.on_packet(data, pkt)
        if data == self._last_raw:
            # Two identical notifications in a row cannot both be real: the counter moves.
            # Seen when a stale BLE subscription survives a reconnect.
            self._warn("duplicates", "duplicate notification dropped")
            return None
        self._last_raw = data
        self._since_start["notifications"] += 1
        self._lengths[len(data)] += 1
        if pkt is None:
            self._warn("undecodable", f"undecodable notification of {len(data)} bytes dropped "
                                      "(truncated? check the BLE MTU)")
            return None
        for tag, payload in pkt.unknown:
            self._warn(f"unknown_0x{tag:02x}",
                       f"record 0x{tag:02x} ({len(payload)} bytes) not decoded by this xonpy version: "
                       "its samples are dropped")
        if pkt.samples:
            self._since_start["samples"] += len(pkt.samples)
        elif (self._since_start["notifications"] == self.NO_SAMPLE_WARNING
              and not self._since_start["samples"]):
            self._warn("no_samples", f"{self.NO_SAMPLE_WARNING} notifications and no sample decoded; "
                                     f"lengths {dict(self._lengths)}")
        chunk = self._builder(pkt, t) if pkt else None
        if chunk is None:
            return None
        if chunk.restart:
            self._emit("headset restarted its sample counter")
        if self.on_chunk:
            self.on_chunk(chunk)
        for q in self._queues:
            if q.full():          # slow consumer: drop the oldest
                q.get_nowait()
            q.put_nowait(chunk)
        return chunk

    def _end_streams(self):
        for q in self._queues:
            if q.full():
                q.get_nowait()
            q.put_nowait(None)

    async def stream(self, maxsize=2000):
        """Async iterator of Chunks until the source is closed."""
        q = asyncio.Queue(maxsize)
        self._queues.append(q)
        try:
            while (chunk := await q.get()) is not None:
                yield chunk
        finally:
            self._queues.remove(q)

    async def __aenter__(self):
        await self.connect()
        await self.start()
        return self

    async def __aexit__(self, *exc):
        await self.close()


class XonClient(_Source):
    """BLE connection to one X.on headset.

    reconnect: after an unexpected drop, try again every reconnect_delay seconds until close().
    Each attempt waits up to connect_timeout for the headset; the scan is repeated only when
    the Bluetooth stack no longer knows the device. After a drop the headset keeps recording,
    so a reconnect resumes the running session when it can (no mode write: the sample counter
    continues and the loss is exact), and restarts it otherwise (e.g. after a power cycle).

    start_timeout: seconds without any notification after a start before a warning (or, when
    resuming, before the session is restarted).
    """

    def __init__(self, address=None, *, rate=250, gain=8, highpass=0.5, mode="eeg",
                 reconnect=True, scan_timeout=15.0, connect_timeout=20.0, reconnect_delay=1.0,
                 start_timeout=2.0):
        super().__init__()
        if rate not in RATES:
            raise ValueError(f"rate must be one of {RATES}")
        if mode not in ("eeg", "impedance"):
            raise ValueError("mode must be 'eeg' or 'impedance'")
        self.address = address
        self.rate, self.gain, self.highpass, self.mode = rate, gain, highpass, mode
        self.reconnect = reconnect
        self.scan_timeout, self.connect_timeout = scan_timeout, connect_timeout
        self.reconnect_delay = reconnect_delay
        self.start_timeout = start_timeout
        self.ble = None          # the BleakClient, for raw GATT access
        self.device = None
        self._known_address = None
        self._configure = True
        self._streaming = False
        self._closing = False
        self._reconnect_task = None
        self._resuming = False
        self._watchdog = None
        self._restart_task = None

    @property
    def is_connected(self):
        return bool(self.ble and self.ble.is_connected)

    SELECT_WINDOW = 5.0   # s of scanning to see every X.on in range when no address is given

    async def find(self):
        """Scan for the headset: the given address, else the one already used (so that a
        reconnect never moves to another X.on in range), else the only X.on in range. With
        more than one X.on in range (another headset, an emulator) it refuses to choose."""
        scanner = _bleak().BleakScanner
        address = self.address or self._known_address
        if address:
            dev = await scanner.find_device_by_address(address, timeout=self.scan_timeout)
        else:
            found = await scan(min(self.scan_timeout, self.SELECT_WINDOW))
            if len(found) > 1:
                names = ", ".join(f"{d.name} {d.address}" for d, _ in found)
                raise RuntimeError(f"{len(found)} X.on in range ({names}): choose one with --address")
            dev = found[0][0] if found else await scanner.find_device_by_filter(
                lambda d, ad: (ad.local_name or d.name or "").startswith(xp.NAME_PREFIX),
                timeout=max(self.scan_timeout - self.SELECT_WINDOW, 0.1))
        if dev is None:
            raise RuntimeError("X.on not found. Is it switched on, and is the phone app closed?")
        self._known_address = dev.address
        return dev

    async def _release(self):
        """Disconnect the previous BleakClient, if any.

        With bleak >= 3.0 a client that lost its link keeps its D-Bus connection until
        disconnect() is called, and BlueZ re-enables that client's notifications when the
        headset reconnects: every notification would then arrive twice."""
        old, self.ble = self.ble, None
        if old is None:
            return
        try:
            await asyncio.wait_for(old.disconnect(), 10)
        except Exception as e:
            self._emit(f"releasing the old connection failed: {e!r}")

    async def connect(self, read_info=True):
        """Find the headset (unless already known), connect, and read its information."""
        self._closing = False
        await self._release()
        self.device = self.device or await self.find()
        self._emit(f"connecting to {self.device.name} {self.device.address}")
        self.ble = _bleak().BleakClient(self.device, disconnected_callback=self._on_ble_disconnect,
                                        timeout=self.connect_timeout)
        await self.ble.connect()
        self._emit("connected")
        if read_info or self.info is None:
            self.info = await self.read_info()

    async def read_info(self) -> DeviceInfo:
        rd = lambda uuid: self.ble.read_gatt_char(uuid)
        res = xp.scales(bytes(await rd(xp.CHR_SCALES)))
        return DeviceInfo(
            name=self.device.name, address=self.device.address,
            serial=bytes(await rd(xp.CHR_SERIAL)).decode("ascii", "replace"),
            version=bytes(await rd(xp.CHR_VERSION)).hex(),
            battery_mv=struct.unpack("<H", await rd(xp.CHR_BATTERY))[0],
            rssi=struct.unpack("<b", await rd(xp.CHR_RSSI))[0],
            resolution_uv=res[0], accel_mg=res[1],
            rate=struct.unpack("<h", await rd(xp.CHR_RATE))[0],
            gain=struct.unpack("<h", await rd(xp.CHR_GAIN))[0],
            highpass=struct.unpack("<f", await rd(xp.CHR_HIGHPASS))[0])

    async def _write(self, uuid, data):
        self._emit(f"write {uuid[:8]} {data.hex()}")
        await self.ble.write_gatt_char(uuid, data, response=True)

    async def _read(self, uuid, fmt):
        raw = bytes(await self.ble.read_gatt_char(uuid))
        self._emit(f"read {uuid[:8]} {raw.hex()}")
        return struct.unpack_from(fmt, raw)[0]

    async def start(self, configure=True):
        """Run the app's start sequence (docs/protocol.md). configure=False keeps the headset's settings."""
        self._configure = configure
        self._resuming = False
        await self._write(xp.CHR_OPTIONS, b"\x00")
        if configure:
            await self._write(xp.CHR_RATE, struct.pack("<h", self.rate))
            await self._write(xp.CHR_GAIN, struct.pack("<h", self.gain))
            await self._write(xp.CHR_HIGHPASS, struct.pack("<f", self.highpass))
        self.info.rate = await self._read(xp.CHR_RATE, "<h")
        self.info.gain = await self._read(xp.CHR_GAIN, "<h")
        self.info.highpass = await self._read(xp.CHR_HIGHPASS, "<f")
        if configure and (self.info.rate, self.info.gain) != (self.rate, self.gain):
            raise RuntimeError(f"headset did not accept rate {self.rate} / gain {self.gain}, "
                               f"reads back {self.info.rate} / {self.info.gain}")
        if self.info.rate not in RATES:
            # e.g. 500 Hz left by a 24-bit session: with options 00 the headset then sends nothing
            raise RuntimeError(f"the headset is set to {self.info.rate} Hz, which it streams only in "
                               "24-bit mode, not supported by this version: use configure=True")
        self._set_scale()
        self._started()
        await self.ble.start_notify(xp.CHR_DATA, self._on_notify)
        self._emit("notify on")
        await self._write(xp.CHR_MODE, bytes([xp.MODES[self.mode]]))
        self._streaming = True
        self._watch_start()

    async def _resume(self):
        """After a reconnect: if the headset is still recording with our settings, enable
        notifications only. Returns False when a full start is needed."""
        mode = await self._read(xp.CHR_MODE, "<B")
        if mode != xp.MODES[self.mode]:
            return False                          # e.g. 0 after a power cycle
        rate = await self._read(xp.CHR_RATE, "<h")
        gain = await self._read(xp.CHR_GAIN, "<h")
        highpass = await self._read(xp.CHR_HIGHPASS, "<f")
        if (rate, gain) != (self.info.rate, self.info.gain) or abs(highpass - self.info.highpass) > 1e-6:
            return False
        self._started()
        self._resuming = True
        await self.ble.start_notify(xp.CHR_DATA, self._on_notify)
        self._emit("notify on, resuming the running session")
        self._watch_start()
        return True

    def _watch_start(self):
        if self._watchdog:
            self._watchdog.cancel()
        self._watchdog = asyncio.get_running_loop().call_later(self.start_timeout, self._check_started)

    def _check_started(self):
        self._watchdog = None
        if self._since_start["notifications"] or self._closing or not self._streaming:
            return
        if self._resuming:
            self._resume_failed(f"no notification within {self.start_timeout:g} s")
        else:
            self._warn("no_notifications", f"no notification within {self.start_timeout:g} s of the start "
                                           f"(rate {self.info.rate} Hz)")

    def _resume_failed(self, why):
        self._resuming = False
        self._emit(f"cannot resume ({why}): restarting the session")
        if self._restart_task is None or self._restart_task.done():
            self._restart_task = asyncio.ensure_future(self._restart_session())

    async def _restart_session(self):
        try:
            await self.ble.stop_notify(xp.CHR_DATA)
            await self.start(self._configure)
        except Exception as e:
            self._emit(f"restarting the session failed: {e!r}")   # a drop: the reconnect handles it

    async def stop(self):
        """Stop streaming, stay connected."""
        self._streaming = False
        self._resuming = False
        if self.is_connected:
            await self.ble.stop_notify(xp.CHR_DATA)
            self._emit("notify off")
            await self._write(xp.CHR_MODE, bytes([xp.MODE_STOP]))

    async def close(self):
        """Stop, disconnect, end stream() iterators. No reconnect after this."""
        self._closing = True
        if self._watchdog:
            self._watchdog.cancel()
        tasks = [t for t in (self._reconnect_task, self._restart_task)
                 if t and not t.done() and t is not asyncio.current_task()]
        for task in tasks:
            task.cancel()
        if tasks:
            # Let them unwind before disconnecting. A connect that is cancelled while BlueZ
            # waits for the headset sends Disconnect on the client's D-Bus connection, which
            # cancels the pending Connect; disconnecting the client now would close that
            # connection first, and bluetoothd would complete the Connect later on its own,
            # leaving the headset connected to nobody (and not advertising).
            await asyncio.wait(tasks, timeout=10)
        try:
            await self.stop()
        except Exception as e:
            self._emit(f"stop sequence failed: {e}")
        if self.ble:
            await self.ble.disconnect()
        self._end_streams()

    def _on_notify(self, _, data):
        before = self._since_start["notifications"]
        chunk = self._deliver(bytes(data), time.time())
        if not self._resuming or self._since_start["notifications"] == before:   # not resuming, or a duplicate
            return
        if chunk is not None and not chunk.restart:
            self._resuming = False
            self._emit("resumed the running session")
        else:
            # Not our session (another central may have changed it meanwhile), or not decodable.
            self._resume_failed("the stream does not continue the session")

    def _on_ble_disconnect(self, client):
        if client is not self.ble:
            return               # a client already replaced by a newer one
        self._emit("disconnected")
        if self.on_disconnect:
            self.on_disconnect()
        reconnecting = self._reconnect_task is not None and not self._reconnect_task.done()
        if self._streaming and self.reconnect and not self._closing and not reconnecting:
            self._reconnect_task = asyncio.ensure_future(self._reconnect())

    RESCAN_AFTER = 3   # consecutive failed reconnect attempts before scanning again anyway

    @staticmethod
    def _forgotten(e):
        """bleak's ways of saying that the Bluetooth stack no longer knows the device. BlueZ
        removes a device about 30 s after it was last seen; bleak then raises a plain
        BleakError("device 'dev_…' not found") before it gets to BleakDeviceNotFoundError."""
        exc = _bleak().exc
        return isinstance(e, exc.BleakDeviceNotFoundError) or (
            isinstance(e, exc.BleakError) and re.search(r"device '[^']*' not found", str(e)) is not None)

    async def _reconnect(self):
        t0, attempts, failures = time.monotonic(), 0, 0
        while not self._closing:
            await asyncio.sleep(self.reconnect_delay)
            attempts += 1
            try:
                await self.connect(read_info=False)
                if not await self._resume():
                    await self.start(self._configure)
            except Exception as e:
                failures += 1
                self._emit(f"reconnect failed: {e!r}")
                if self.device is not None and (self._forgotten(e) or failures % self.RESCAN_AFTER == 0):
                    self.device = None    # scan again, for the same address: the scan also lets
                                          # the stack see the headset's advertising again
                    self._emit(f"scanning again for {self._known_address}")
                continue
            self._emit("reconnected")
            self._emit(f"outage {time.monotonic() - t0:.1f} s, {attempts} attempt(s)")
            return


class ReplaySource(_Source):
    """Plays back an xon_record.py recording (or xon_notify.csv) with the original pacing.

    speed=0 plays as fast as possible."""

    def __init__(self, path, speed=1.0, loop=False):
        super().__init__()
        self.path, self.speed, self.loop = path, speed, loop
        self._task = None

    async def connect(self):
        self.rows = [(t, d) for t, kind, d in xp.read_rows(self.path) if kind == "notify"]
        if not self.rows:
            raise RuntimeError(f"no notifications in {self.path}")
        self.info = DeviceInfo(name="replay", address=self.path, serial="replay", rate=250, gain=8)
        formats = {"e2951401": ("rate", "<h"), "e2951403": ("gain", "<h"), "e2951405": ("highpass", "<f")}
        for _, kind, data in xp.read_rows(self.path):
            parts = data.split()
            if kind == "event" and len(parts) == 3 and parts[0] == "read" and parts[1] in formats:
                field, fmt = formats[parts[1]]
                try:
                    setattr(self.info, field, struct.unpack(fmt, bytes.fromhex(parts[2]))[0])
                except (ValueError, struct.error):
                    pass
        self._emit(f"replaying {self.path} ({len(self.rows)} packets, {self.info.rate} Hz, "
                   f"gain {self.info.gain}, highpass {self.info.highpass:g} Hz)")

    async def start(self, configure=True):
        self._set_scale()
        self._started()
        self._task = asyncio.ensure_future(self._run())

    async def _run(self):
        while True:
            t0, w0 = self.rows[0][0], time.monotonic()
            for t, data in self.rows:
                delay = (t - t0) / self.speed - (time.monotonic() - w0) if self.speed else 0
                await asyncio.sleep(max(delay, 0))   # sleep(0) still lets consumers keep up
                self._deliver(bytes.fromhex(data), time.time())
            if not self.loop:
                break
            self._builder.reset()
            self._last_raw = None
        self._emit("replay finished")
        self._end_streams()

    async def stop(self):
        if self._task:
            self._task.cancel()

    async def close(self):
        await self.stop()
        self._end_streams()
