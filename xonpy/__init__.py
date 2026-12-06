"""Brain Products X.on EEG headset over BLE, without the phone app.

    import asyncio, xonpy

    async def main():
        async with xonpy.XonClient() as headset:
            async for chunk in headset.stream():
                print(chunk.eeg.shape, chunk.eeg.mean(0))   # (6, 7) uV, F3 F4 C3 Cz C4 P3 P4

    asyncio.run(main())

LSL: xonpy.lsl.LslOutlet (needs pylsl), or `python -m xonpy lsl`.

The names below are imported on first use, so `import xonpy.protocol` needs only the
standard library, and the replay and the data classes work without bleak.
"""
__version__ = "0.1.2"

_EXPORTS = {
    "XonClient": "client", "ReplaySource": "client", "DeviceInfo": "client", "scan": "client",
    "RATES": "client", "Chunk": "data", "ChunkBuilder": "data", "EEG_NAMES": "data",
}
__all__ = list(_EXPORTS)


def __getattr__(name):
    if name in _EXPORTS:
        import importlib
        return getattr(importlib.import_module(f".{_EXPORTS[name]}", __name__), name)
    raise AttributeError(f"module 'xonpy' has no attribute {name!r}")


def __dir__():
    return sorted([*globals(), *_EXPORTS])
