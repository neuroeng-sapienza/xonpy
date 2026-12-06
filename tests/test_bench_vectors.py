"""Replays of short bench recordings (headset on a table, serial and address removed).

bench_reconnect_duplicates.csv  xonpy 0.1.0 after a forced disconnect: every notification twice
                                (a stale BLE subscription), a carry-over of the old session, a
                                restart, and a repeated counter [1, 1, 2, 3, 4, 5]
bench_reconnect_fixed.csv       the same with the old connection released: carry-over, restart
bench_counter_wrap.csv          the counter wraps 65535 -> 0 inside a notification
"""
import asyncio
from pathlib import Path

from xonpy import ReplaySource

DATA = Path(__file__).parent / "data"


def replay(name):
    async def run():
        src = ReplaySource(DATA / name, speed=0)
        packets, events = [], []
        src.on_packet = lambda raw, pkt: packets.append(raw)
        src.on_event = events.append
        async with src:
            chunks = [c async for c in src.stream()]
        return src, chunks, packets, events
    return asyncio.run(run())


def totals(chunks):
    return (sum(c.lost for c in chunks), sum(c.restart for c in chunks), sum(c.anomalies for c in chunks))


def test_reconnect_with_duplicates():
    src, chunks, packets, events = replay("bench_reconnect_duplicates.csv")
    assert len(packets) == 54                    # on_packet sees everything, duplicates included
    assert src.counters["duplicates"] == 22
    assert len(chunks) == 32                     # 10 before the drop, 2 carried over, 20 after
    assert totals(chunks) == (528, 1, 1)         # the outage, the restart, the repeated counter
    assert [c.restart for c in chunks].index(True) == 12
    assert "warning: duplicate notification dropped" in events
    assert events.count("headset restarted its sample counter") == 1
    assert src.info.highpass == 0.5


def test_reconnect_fixed():
    src, chunks, packets, events = replay("bench_reconnect_fixed.csv")
    assert src.counters["duplicates"] == 0
    assert len(chunks) == len(packets) == 41
    assert totals(chunks) == (582, 1, 0)
    assert chunks[10].lost == 582 and chunks[11].restart


def test_counter_wrap():
    src, chunks, packets, events = replay("bench_counter_wrap.csv")
    assert len(chunks) == 17
    assert totals(chunks) == (0, 0, 0)
    assert (src.info.rate, src.info.gain, src.info.highpass) == (250, 8, 0.5)
