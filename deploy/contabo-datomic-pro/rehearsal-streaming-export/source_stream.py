"""Bounded callback adapter between native frame producer and authenticated spool.
No subprocess creation, source opening, transport, key or activation authority.
Trusted caller supplies independently admitted source and process supervision.
"""
import hashlib
import json
import struct
import spool

MAX_META = 65536

def read_record(read_exact):
    """Exact-read interface (size,eof=False) -> bytes; allow EOF only at boundary."""
    def grab(size, eof=False):
        data = read_exact(size, eof=eof)
        if eof and data is None:
            return None
        spool.require(type(data) is bytes and len(data) == size)
        return data
    prefix = grab(4, eof=True)
    if prefix is None:
        return None
    size = struct.unpack(">I", prefix)[0]
    spool.require(0 < size <= MAX_META)
    def unique(pairs):
        out={}
        for key,value in pairs:
            spool.require(key not in out)
            out[key]=value
        return out
    try:
        meta=json.loads(grab(size), object_pairs_hook=unique)
        spool.require(type(meta) is dict)
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise spool.Refused("native-frame-protocol-refused") from None
    if set(meta)=={"terminal"}:
        spool.require(type(meta["terminal"]) is dict and set(meta["terminal"])==spool.TERMINAL_KEYS)
        return meta,None
    spool.require(set(meta)==spool.META_KEYS)
    header=grab(8)
    frame_size=struct.unpack(">Q",header)[0]
    spool.require(0 < frame_size <= spool.MAX_RECORD)
    frame=header+grab(frame_size)
    spool.require(hashlib.sha256(frame).hexdigest()==meta["frameSha256"])
    return meta,frame

def capture(writer, read_exact, finish_process, acknowledge):
    """Consume one source segment; terminal and process success must both hold.
    Publish only already durable checkpoints to caller. On failure caller closes
    spool and recovers via externally acknowledged prefix; never retry in place.
    Caller owns process timeout/termination and durable checkpoint storage.
    acknowledge must return exactly True only after durable acceptance.
    No activation or data authority follows from this function.
    """
    spool.require(callable(read_exact) and callable(finish_process) and callable(acknowledge))
    try:
        return _capture(writer,read_exact,finish_process,acknowledge)
    except BaseException:
        writer.closed=True
        writer.failed=True
        raise

def _capture(writer,read_exact,finish_process,acknowledge):
    last=writer.checkpoint()
    spool.require(not last["complete"])
    while True:
        item=read_record(read_exact)
        spool.require(item is not None)
        meta,frame=item
        if frame is None:
            # Check EOF and exact successful producer exit BEFORE final manifest.
            spool.require(read_record(read_exact) is None)
            spool.require(finish_process() is True)
            # Final flush is checkpointed separately, even if manifest write fails.
            committed=writer.flush()
            if committed != last:
                spool.require(acknowledge(committed) is True)
            result=writer.finish(meta["terminal"])
            spool.require(acknowledge(result["checkpoint"]) is True)
            return result
        writer.add(meta,frame)
        committed=writer.checkpoint()
        if committed != last:
            spool.require(acknowledge(committed) is True)
            last=committed
