"""Warnings instead of silent data loss, and imports without optional packages."""
import struct
import subprocess
import sys
from pathlib import Path

from xonpy import ReplaySource

from test_protocol import CAPTURE, capture_packets

ROOT = Path(__file__).parent.parent


def source():
    src = ReplaySource(CAPTURE)
    src.info = None
    events = []
    src.on_event = events.append
    src._builder.configure(0.298, 0.015625, 250)
    return src, events


def record_93(seq):
    """A 24-bit record with the extra value (options 03): not decoded by xonpy 0.1.x."""
    return bytes([0x93, 34]) + struct.pack("<HH", seq, 0) + bytes(30)


def trailer(t_ms, last):
    return bytes([0xB0, 14]) + struct.pack("<IIHbHB", t_ms, 0, last, -50, 4000, 3)


def test_unknown_records_are_reported_not_silent():
    src, events = source()
    for i in range(60):
        src._deliver(b"".join(record_93(6 * i + j + 1) for j in range(6)) + trailer(24 * i + 23, 6 * i + 6), 0.0)
    warnings = [e for e in events if e.startswith("warning:")]
    assert warnings[0].startswith("warning: record 0x93 (34 bytes) not decoded")
    assert any("50 notifications and no sample decoded" in w and "232" in w for w in warnings)
    assert src.counters["unknown_0x93"] == 360


def test_undecodable_notification_is_reported():
    src, events = source()
    good = capture_packets()[0]
    src._deliver(good[:-3], 0.0)               # truncated, e.g. by a small BLE MTU
    assert src.counters["undecodable"] == 1
    assert events == ["warning: undecodable notification of 163 bytes dropped (truncated? check the BLE MTU)"]


def test_warnings_are_rate_limited():
    src, events = source()
    for i in range(150):
        src._warn("x", "something")
    assert events == ["warning: something", "warning: something (10 so far)", "warning: something (100 so far)"]


def run_python(code):
    return subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)


def test_protocol_imports_with_the_standard_library_only():
    r = run_python("import sys; sys.modules['bleak'] = None; sys.modules['numpy'] = None\n"
                   "import xonpy.protocol as xp; print(xp.parse(bytes.fromhex('b00e' + '00' * 14)).trailer)")
    assert r.returncode == 0, r.stderr


def test_replay_works_without_bleak():
    r = run_python("import sys, asyncio; sys.modules['bleak'] = None\n"
                   "from xonpy import ReplaySource\n"
                   f"src = ReplaySource({str(CAPTURE)!r}, speed=0)\n"
                   "async def main():\n"
                   "    async with src:\n"
                   "        return sum([len(c.seq) async for c in src.stream()])\n"
                   "print(asyncio.run(main()))")
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "4362"


def test_fast_replay_keeps_every_chunk():
    import asyncio

    async def run():
        src = ReplaySource(CAPTURE, speed=0)
        async with src:
            return [c async for c in src.stream(maxsize=50)]

    assert len(asyncio.run(run())) == 727       # more than the queue holds: the consumer keeps up
