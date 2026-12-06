"""XonClient's reconnect logic against a fake bleak (no Bluetooth needed)."""
import asyncio
import struct
import types

import pytest

from xonpy import XonClient, client
from xonpy import protocol as xp

READS = {xp.CHR_SCALES: bytes.fromhex("8096184000007a4100000000"), xp.CHR_SERIAL: b"TEST0000000",
         xp.CHR_VERSION: bytes.fromhex("33030501"), xp.CHR_BATTERY: struct.pack("<H", 4000),
         xp.CHR_RSSI: struct.pack("<b", -50), xp.CHR_RATE: struct.pack("<h", 250),
         xp.CHR_GAIN: struct.pack("<h", 8), xp.CHR_HIGHPASS: struct.pack("<f", 0.5)}


def notification(first_seq, t_ms, n=6):
    seqs = [(first_seq + j) & 0xFFFF for j in range(n)]
    body = b"".join(bytes([0x90, 23]) + struct.pack("<HH8h3b", s, 0, *([s % 100] * 8), 0, 0, 64) for s in seqs)
    return body + bytes([0xB0, 14]) + struct.pack("<IIHbHB", t_ms, 0, seqs[-1], -50, 4000, 3)


class Fake:
    """A fake bleak module: records what xonpy does, fails connects on request."""

    class BleakError(Exception):
        pass

    class DeviceNotFound(BleakError):
        pass

    def __init__(self):
        self.clients, self.scans, self.reads, self.writes = [], 0, [], []
        self.scanned_addresses = []
        self.failures = []          # exceptions to raise on the next connect() calls
        self.mode = 0               # Recording Mode: kept across drops, 0 after a power cycle
        self.block_connect = False  # connect() waits, as BlueZ does for a device that is silent
        self.cancelled_connects = 0 # pending connects cancelled cleanly in BlueZ
        self.orphans = 0            # pending connects left in BlueZ: completed later, held by nobody
        self.values = dict(READS)
        fake = self

        class Device:
            name, address = "X.on TEST", "00:00:00:00:00:01"

        self.visible = [Device()]   # what a scan by name sees

        class Scanner:
            @staticmethod
            async def find_device_by_filter(f, timeout):
                fake.scans += 1
                return Device()

            @staticmethod
            async def discover(timeout, return_adv):
                fake.scans += 1
                return {d.address: (d, types.SimpleNamespace(local_name=d.name, rssi=-50)) for d in fake.visible}

            @staticmethod
            async def find_device_by_address(address, timeout):
                fake.scans += 1
                fake.scanned_addresses.append(address)
                return Device() if address == Device.address else None

        class Client:
            def __init__(self, device, disconnected_callback, timeout):
                self.callback, self.connected, self.disconnects, self.notify = disconnected_callback, False, 0, None
                self.bus_closed = False
                fake.clients.append(self)

            @property
            def is_connected(self):
                return self.connected

            async def connect(self):
                if fake.failures:
                    raise fake.failures.pop(0)
                if fake.block_connect:
                    try:
                        await asyncio.Event().wait()
                    except asyncio.CancelledError:
                        # bleak's clean-up sends Disconnect on its D-Bus connection, which cancels
                        # BlueZ's pending Connect; it fails if that connection is already closed
                        await asyncio.sleep(0)
                        if self.bus_closed:
                            fake.orphans += 1
                        else:
                            fake.cancelled_connects += 1
                        raise
                self.connected = True

            async def disconnect(self):
                self.disconnects += 1
                self.bus_closed = True
                self.connected = False
                self.callback(self)

            def drop(self):                    # the link is lost
                self.connected = False
                self.callback(self)

            async def read_gatt_char(self, uuid):
                fake.reads.append(uuid)
                return bytes([fake.mode]) if uuid == xp.CHR_MODE else fake.values[uuid]

            async def write_gatt_char(self, uuid, data, response):
                fake.writes.append((uuid, bytes(data)))
                if uuid == xp.CHR_MODE:
                    fake.mode = data[0]

            def mode_writes(self):
                return [d[0] for u, d in fake.writes if u == xp.CHR_MODE]

            async def start_notify(self, uuid, callback):
                self.notify = callback

            async def stop_notify(self, uuid):
                self.notify = None

        self.module = types.SimpleNamespace(BleakClient=Client, BleakScanner=Scanner,
                                            exc=types.SimpleNamespace(BleakDeviceNotFoundError=Fake.DeviceNotFound,
                                                                      BleakError=Fake.BleakError))


@pytest.fixture
def fake(monkeypatch):
    f = Fake()
    monkeypatch.setattr(client, "_bleak", lambda: f.module)
    return f


async def wait_for(cond, timeout=2.0):
    t = asyncio.get_running_loop().time() + timeout
    while not cond():
        assert asyncio.get_running_loop().time() < t, "timed out"
        await asyncio.sleep(0.005)


def test_reconnect_releases_the_old_client_and_keeps_continuity(fake):
    async def run():
        xon = XonClient(reconnect_delay=0.01)
        events, chunks = [], []
        xon.on_event, xon.on_chunk = events.append, chunks.append
        await xon.connect()
        await xon.start()
        first = xon.ble
        first.notify(None, notification(10417, 41688))
        fake.failures = [OSError("timed out"), OSError("timed out")]
        first.drop()
        await wait_for(lambda: "reconnected" in events)
        new = xon.ble
        new.notify(None, notification(11005, 44040))        # carried over from the old session
        new.notify(None, notification(1, 23))               # restart after the mode write
        await xon.close()
        return xon, events, chunks, first, new

    xon, events, chunks, first, new = asyncio.run(run())
    assert "resumed the running session" in events
    assert new.mode_writes() == [1, 0]             # no mode write on reconnect; 0 is close()
    assert first.disconnects == 1                  # B1: the old client is released
    assert len(fake.clients) == 4                  # the first, two failed attempts, the new one
    assert fake.scans == 1                         # B2: the device is kept, no new scan
    assert fake.reads.count(xp.CHR_SERIAL) == 1    # information not read again on reconnect
    assert events.count("disconnected") == 2       # the drop, and close(); not the releases
    assert any(e.startswith("outage") and "3 attempt(s)" in e for e in events)
    assert [c.lost for c in chunks] == [0, 582, 0] and chunks[2].restart


def test_a_drop_during_reconnect_does_not_start_a_second_loop(fake):
    async def run():
        xon = XonClient(reconnect_delay=0.01)
        events = []
        xon.on_event = events.append
        await xon.connect()
        await xon.start()
        orig_start = XonClient.start
        dropped = []

        async def start_and_drop(self, configure=True):
            if not dropped:                 # the link drops again in the middle of the start sequence
                dropped.append(True)
                self.ble.drop()
                raise OSError("not connected")
            await orig_start(self, configure)

        xon.start = start_and_drop.__get__(xon)
        fake.mode = 0                       # power cycle: the reconnect needs a full start
        xon.ble.drop()
        await wait_for(lambda: "reconnected" in events)
        await asyncio.sleep(0.1)                # a second loop would reconnect a second time
        await xon.close()
        return events

    events = asyncio.run(run())
    assert events.count("reconnected") == 1
    assert len(fake.clients) == 3               # the first, the dropped attempt, the good one


def test_device_forgotten_by_the_stack_is_scanned_again(fake):
    async def run():
        xon = XonClient(reconnect_delay=0.01)
        events = []
        xon.on_event = events.append
        await xon.connect()
        await xon.start()
        fake.failures = [Fake.DeviceNotFound("gone")]
        xon.ble.drop()
        await wait_for(lambda: "reconnected" in events)
        await xon.close()

    asyncio.run(run())
    assert fake.scans == 2
    assert fake.scanned_addresses == ["00:00:00:00:00:01"]    # the same headset, not any X.on


def rescan_after(fake, failures):
    async def run():
        xon = XonClient(reconnect_delay=0.01)
        events = []
        xon.on_event = events.append
        await xon.connect()
        await xon.start()
        fake.failures = list(failures)
        xon.ble.drop()
        await wait_for(lambda: "reconnected" in events)
        await xon.close()
        return events
    return asyncio.run(run())


def test_bluez_removing_the_device_triggers_a_scan(fake):
    # BlueZ drops a device about 30 s after it was last seen; bleak 3.1 then raises a plain
    # BleakError, not BleakDeviceNotFoundError (seen on a Pi 5, BlueZ 5.82)
    events = rescan_after(fake, [Fake.BleakError("device 'dev_00_00_00_00_00_01' not found")])
    assert fake.scans == 2 and "scanning again for 00:00:00:00:00:01" in events


def test_repeated_failures_trigger_a_scan(fake):
    rescan_after(fake, [OSError("timed out")] * 2)
    assert fake.scans == 1                       # two failures: keep waiting for the known device
    rescan_after(fake, [OSError("timed out")] * 3)
    assert fake.scans == 1 + 1 + 1               # the second run's first scan, then one rescan


def test_duplicates_from_a_stale_subscription_are_dropped(fake):
    async def run():
        xon = XonClient(reconnect_delay=0.01)
        chunks, raw = [], []
        xon.on_chunk = chunks.append
        xon.on_packet = lambda data, pkt: raw.append(data)
        await xon.connect()
        await xon.start()
        for i in range(5):
            n = notification(1 + 6 * i, 23 + 24 * i)
            xon.ble.notify(None, n)
            xon.ble.notify(None, n)
        await xon.close()
        return xon, chunks, raw

    xon, chunks, raw = asyncio.run(run())
    assert len(raw) == 10 and len(chunks) == 5
    assert xon.counters["duplicates"] == 5
    assert sum(c.lost for c in chunks) == 0


def run_reconnect(fake, after_resume, **kw):
    """Start, drop, reconnect; after_resume(xon, client) runs once the new client exists."""
    async def run():
        xon = XonClient(reconnect_delay=0.01, **kw)
        events, chunks = [], []
        xon.on_event, xon.on_chunk = events.append, chunks.append
        await xon.connect()
        await xon.start()
        xon.ble.notify(None, notification(1, 23))
        first = xon.ble
        first.drop()
        await wait_for(lambda: "reconnected" in events)
        await after_resume(xon, xon.ble)
        await xon.close()
        return xon, events, chunks
    return asyncio.run(run())


def test_power_cycle_needs_a_full_start(fake):
    async def run():
        xon = XonClient(reconnect_delay=0.01)
        events = []
        xon.on_event = events.append
        await xon.connect()
        await xon.start()
        fake.mode = 0                                  # the headset was switched off and on
        xon.ble.drop()
        await wait_for(lambda: "reconnected" in events)
        await xon.close()
        return events
    events = asyncio.run(run())
    assert [d[0] for u, d in fake.writes if u == xp.CHR_MODE] == [1, 1, 0]
    assert not any("resum" in e for e in events)


def test_resume_counts_the_outage_exactly(fake):
    async def after(xon, new):
        new.notify(None, notification(1 + 6 + 798, 23 + 4 * 804))   # 798 samples lost
    xon, events, chunks = run_reconnect(fake, after)
    assert "resumed the running session" in events
    assert [c.lost for c in chunks] == [0, 798] and not any(c.restart for c in chunks)


def test_resume_falls_back_when_the_stream_is_not_ours(fake):
    async def after(xon, new):
        new.notify(None, notification(1, 19))         # a new session, not the one we left
        await wait_for(lambda: [d[0] for u, d in fake.writes if u == xp.CHR_MODE] == [1, 1])
    xon, events, chunks = run_reconnect(fake, after)
    assert "cannot resume (the stream does not continue the session): restarting the session" in events
    assert [d[0] for u, d in fake.writes if u == xp.CHR_MODE] == [1, 1, 0]


def test_resume_falls_back_when_nothing_arrives(fake):
    async def after(xon, new):
        await wait_for(lambda: [d[0] for u, d in fake.writes if u == xp.CHR_MODE] == [1, 1])
    xon, events, chunks = run_reconnect(fake, after, start_timeout=0.05)
    assert any(e.startswith("cannot resume (no notification within 0.05 s)") for e in events)


def test_a_silent_start_is_reported(fake):
    async def run():
        xon = XonClient(start_timeout=0.05)
        events = []
        xon.on_event = events.append
        await xon.connect()
        await xon.start()
        await asyncio.sleep(0.1)
        await xon.close()
        return events
    events = asyncio.run(run())
    assert "warning: no notification within 0.05 s of the start (rate 250 Hz)" in events


def test_500_hz_without_configuring_is_refused(fake):
    fake.values[xp.CHR_RATE] = struct.pack("<h", 500)   # left by a 24-bit session

    async def run():
        xon = XonClient()
        await xon.connect()
        with pytest.raises(RuntimeError, match="500 Hz"):
            await xon.start(configure=False)
        await xon.close()
    asyncio.run(run())
    assert 1 not in [d[0] for u, d in fake.writes if u == xp.CHR_MODE]   # never started


def test_several_x_on_in_range_are_refused(fake):
    fake.visible.append(types.SimpleNamespace(name="X.on EMULATOR", address="00:00:00:00:00:02"))

    async def run():
        xon = XonClient()
        with pytest.raises(RuntimeError, match="2 X.on in range .*00:00:00:00:00:02.*--address"):
            await xon.connect()
        assert not fake.clients                   # no connection attempted

    asyncio.run(run())


def test_sigterm_stops_like_ctrl_c(tmp_path):
    """`xonpy lsl` under systemd: SIGTERM must run the stop sequence (here, a replay's close)."""
    import os, signal, subprocess, sys, time
    if os.name != "posix":
        pytest.skip("SIGTERM handling is POSIX-only")
    pytest.importorskip("pylsl")
    from test_protocol import CAPTURE
    p = subprocess.Popen([sys.executable, "-u", "-m", "xonpy", "lsl", "--replay", str(CAPTURE), "--loop"],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    out, deadline = [], time.monotonic() + 30
    for line in p.stdout:
        out.append(line)
        if line.startswith("LSL:") or time.monotonic() > deadline:
            break
    p.send_signal(signal.SIGTERM)
    rest, _ = p.communicate(timeout=20)
    text = "".join(out) + rest
    assert p.returncode == 0, text
    assert text.rstrip().endswith("stopped"), text


def test_close_during_a_reconnect_cancels_the_pending_connect(fake):
    """close() while a reconnect waits for a silent headset: BlueZ's pending Connect must be
    cancelled, or bluetoothd completes it later and the headset is held by nobody."""
    async def run():
        xon = XonClient(reconnect_delay=0.01)
        events = []
        xon.on_event = events.append
        await xon.connect()
        await xon.start()
        fake.block_connect = True                 # the headset went silent (battery, range)
        xon.ble.drop()
        await wait_for(lambda: len(fake.clients) == 2)
        await asyncio.sleep(0.01)                 # the new client is waiting in connect()
        await xon.close()
        await asyncio.sleep(0.05)                 # any clean-up still pending runs now
    asyncio.run(run())
    assert (fake.cancelled_connects, fake.orphans) == (1, 0)
