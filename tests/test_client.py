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

    class DeviceNotFound(Exception):
        pass

    def __init__(self):
        self.clients, self.scans, self.reads = [], 0, []
        self.failures = []          # exceptions to raise on the next connect() calls
        fake = self

        class Device:
            name, address = "X.on TEST", "00:00:00:00:00:01"

        class Scanner:
            @staticmethod
            async def find_device_by_filter(f, timeout):
                fake.scans += 1
                return Device()

        class Client:
            def __init__(self, device, disconnected_callback, timeout):
                self.callback, self.connected, self.disconnects, self.notify = disconnected_callback, False, 0, None
                fake.clients.append(self)

            @property
            def is_connected(self):
                return self.connected

            async def connect(self):
                if fake.failures:
                    raise fake.failures.pop(0)
                self.connected = True

            async def disconnect(self):
                self.disconnects += 1
                self.connected = False
                self.callback(self)

            def drop(self):                    # the link is lost
                self.connected = False
                self.callback(self)

            async def read_gatt_char(self, uuid):
                fake.reads.append(uuid)
                return READS[uuid]

            async def write_gatt_char(self, uuid, data, response):
                pass

            async def start_notify(self, uuid, callback):
                self.notify = callback

            async def stop_notify(self, uuid):
                self.notify = None

        self.module = types.SimpleNamespace(BleakClient=Client, BleakScanner=Scanner,
                                            exc=types.SimpleNamespace(BleakDeviceNotFoundError=Fake.DeviceNotFound))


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
