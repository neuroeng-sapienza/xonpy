"""Continuity: lost samples and restarts from the counter and time_ms (synthetic packets)."""
from xonpy import protocol as xp


def pkt(seqs, t_ms, last_seq=None):
    samples = [xp.Sample(s & 0xFFFF, 0, (0,) * 8, (0, 0, 0)) for s in seqs]
    last = samples[-1].seq if last_seq is None else last_seq
    return xp.Packet(samples, xp.Trailer(t_ms, 0, last, -50, 4000, 3))


def run(packets, rate=250):
    c = xp.Continuity(rate)
    return c, [c.feed(p) for p in packets]


def stream(first_seq, n_packets, t_first, n=6, period=4, start=0):
    """n_packets consecutive notifications of n samples; time_ms of the last sample."""
    out = []
    for i in range(start, start + n_packets):
        seqs = [first_seq + i * n + j for j in range(n)]
        out.append(pkt(seqs, t_first + (i * n + n - 1) * period))
    return out


def test_continuous_with_wrap_inside_a_notification():
    c, gaps = run([pkt([65527, 65528, 65529, 65530, 65531, 65532], 262134),
                   pkt([65533, 65534, 65535, 0, 1, 2], 262158),
                   pkt([3, 4, 5, 6, 7, 8], 262182)])
    assert all(g == xp.Gap() for g in gaps)
    assert (c.lost, c.restarts, c.anomalies) == (0, 0, 0)


def test_one_notification_missing():
    ps = stream(100, 3, 399)
    c, gaps = run([ps[0], ps[2]])
    assert gaps[1].lost == 6 and not gaps[1].restart


def test_restart_from_a_counter_above_32768():
    # xonpy 0.1.0 counted this as 16 664 lost samples
    old = pkt(list(range(48867, 48873)), 4 * 48872 - 1)
    new = pkt([1, 2, 3, 4, 5, 6], 23)
    c, gaps = run([old, new])
    assert gaps[1] == xp.Gap(restart=True)
    t = xp.SeqTracker()
    for s in [48872, 1]:
        t.feed(s)
    assert t.lost == 16664


def test_restart_from_a_counter_below_32768():
    c, gaps = run([pkt(list(range(11005, 11011)), 44040), pkt([1, 2, 3, 4, 5, 6], 23)])
    assert gaps[1].restart and gaps[1].lost == 0


def test_carry_over_gap_then_restart():
    # bench reconnect with the fix: 10422 -> 11005 carried over (582 lost), then a restart
    c, gaps = run([pkt(list(range(10417, 10423)), 41688),
                   pkt(list(range(11005, 11011)), 44040),
                   pkt([1, 2, 3, 4, 5, 6], 23)])
    assert gaps[1] == xp.Gap(lost=582)
    assert gaps[2] == xp.Gap(restart=True)


def test_outage_longer_than_one_counter_wrap():
    before = pkt(list(range(995, 1001)), 3999)
    first = 1000 + 75000 + 1                          # 75 000 samples lost (300 s at 250 Hz)
    after = pkt([first + j for j in range(6)], 3999 + (75001 + 5) * 4)
    c, gaps = run([before, after])
    assert gaps[1] == xp.Gap(lost=75000)


def test_long_outage_with_time_ms_drift():
    # time_ms runs about 27 ppm fast on the sample count: 1 h of outage = about 24 samples
    before = pkt(list(range(995, 1001)), 3999)
    lost = 900_000
    first = 1000 + lost + 1
    t = 3999 + round((lost + 1 + 5) * 4 * (1 + 27e-6))
    c, gaps = run([before, pkt([first + j for j in range(6)], t)])
    assert gaps[1] == xp.Gap(lost=lost)


def test_session_restarted_twice_quickly():
    # an old session that delivered one notification: its time_ms is still small
    c, gaps = run([pkt([1, 2, 3, 4, 5, 6], 23), pkt([1, 2, 3, 4, 5, 6], 27)])
    assert gaps[1].restart
    c, gaps = run([pkt([1, 2, 3, 4, 5, 6], 23), pkt([1, 2, 3, 4, 5, 6], 23, last_seq=6)])
    assert gaps[1] == xp.Gap(anomalies=1)        # the same notification again


def test_repeated_counter_after_a_restart():
    c, gaps = run([pkt(list(range(8877, 8883)), 297679), pkt([1, 1, 2, 3, 4, 5], 19),
                   pkt([6, 7, 8, 9, 10, 11], 43)])
    assert gaps[1] == xp.Gap(restart=True, anomalies=1)
    assert gaps[2] == xp.Gap()


def test_trailer_mismatch_is_an_anomaly():
    c, gaps = run([pkt([1, 2, 3, 4, 5, 6], 23, last_seq=7)])
    assert gaps[0].anomalies == 1


def test_time_ms_jitter_is_tolerated():
    seqs, t, out = 1, 23, []
    for step in [24, 23, 25, 24, 25, 23, 24] * 20:
        out.append(pkt([seqs + j for j in range(6)], t))
        seqs += 6
        t += step
    c, gaps = run(out)
    assert (c.lost, c.restarts, c.anomalies) == (0, 0, 0)


def test_rates_125_and_500():
    c, gaps = run(stream(1, 50, 31, n=4, period=8), rate=125)
    assert (c.lost, c.restarts) == (0, 0)
    ps = stream(1, 50, 11, n=6, period=2)
    c, gaps = run([ps[0], ps[1], ps[3]], rate=500)
    assert [g.lost for g in gaps] == [0, 0, 6]


def test_without_rate_the_period_is_learned():
    ps = stream(1, 10, 23)
    c, gaps = run([ps[0], ps[1], ps[2], ps[4]], rate=None)
    assert [g.lost for g in gaps] == [0, 0, 0, 6]
    c.feed(pkt([1, 2, 3, 4, 5, 6], 23))
    assert c.restarts == 1
