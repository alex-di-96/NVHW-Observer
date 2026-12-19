"""Offline decoder for the passive HWTGSP1 R580.178.04 import log."""
import hashlib
import re
import struct

_FIFO = '20801112'
_FALCON = '208001b0'
_COMMANDS = {_FIFO, _FALCON, '20800a40', '20800a2a', '00801c02', '00801b02'}
# Internal R580 RM types in FIFO entries, distinct from NV2080 public types.
_ROUTES = {'gr0': 1, 'ce2': 11, 'nvdec0': 29, 'nvenc0': 37}
_VIDEO = {'nvdec0': 0x8f99e100, 'nvenc0': 0xe97b6c00}
# R580 NV0080_CTRL_GR_INFO_INDEX_* indices, also returned by codec-routes --gr-caps.
_GR_FIELDS = {7: 'shader_pipe_count', 9: 'shader_pipe_sub_count', 29: 'gpu_core_count',
              34: 'rt_core_count', 35: 'tensor_core_count'}
_HEAD = re.compile(r'(BEGIN|DATA|END) gpu=(\d{1,2}) cmd=([0-9a-f]{8}) seq=([1-8]) (.*)', re.ASCII)
_BEGIN = re.compile(
    r'source=([12]) transfer=([0-9a-f]{8}) handler=([0-9a-f]{8}) serialized=([01]) '
    r'bytes=(\d{1,10}) captured=(\d{1,6}) count=(\d{1,10}) truncated=([01]) invalid=([01])', re.ASCII)
_DATA = re.compile(r'off=(\d{1,6}) n=(\d{1,2})((?: [0-9a-f]{8}){8})', re.ASCII)


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _start(body):
    match = _BEGIN.fullmatch(body)
    _require(match, 'malformed BEGIN')
    source, tx, rc, serial, size, length, count, trunc, invalid = (
        int(value, 16 if i in (1, 2) else 10) for i, value in enumerate(match.groups()))
    _require(length <= min(65536, size) and max(size, count) <= 0xffffffff, 'bad record size')
    _require(not length or not (tx or rc or serial or invalid), 'untrusted payload')
    return dict(source='wire' if source == 1 else 'cache', transfer=tx, handler=rc,
                serialized=bool(serial), bytes=size, captured=length, count=count,
                truncated=bool(trunc), invalid=bool(invalid))


def _append(body, size, data):
    match = _DATA.fullmatch(body)
    _require(match, 'malformed DATA')
    off, length = map(int, match.groups()[:2])
    _require(off == len(data) and 0 < length == min(32, size-off), 'invalid DATA offset or size')
    chunk = struct.pack('<8I', *(int(x, 16) for x in match[3].split()))
    _require(not any(chunk[length:]), 'nonzero DATA padding')
    data.extend(chunk[:length])


def _routes(entries=None):
    result = {}
    for name, engine in _ROUTES.items():
        matches = [row for row in entries or () if row['rm_engine'] == engine]
        state, value = 'unknown', None
        if entries is not None:
            if not matches:
                state = 'absent'
            elif len(matches) > 1:
                state = 'ambiguous'
            elif matches[0]['runlist'] == 0xffffffff:
                state = 'invalid'
            else:
                state, value = 'observed', matches[0]['runlist']
        result[name] = dict(rm_engine=engine, status=state, runlist=value)
    return result


def _fifo(data, record):
    _require(record['bytes'] == 3212 and len(data) >= 12, 'unexpected FIFO ABI')
    base, count, more = struct.unpack_from('<IIB', data)
    _require(base < 256 and base % 32 == 0 and count == record['count'] <= 32
             and more in (0, 1) and len(data) == 12 + 100*count, 'invalid FIFO page')
    entries = []
    for pos in range(12, len(data), 100):
        fields = struct.unpack_from('<21I', data, pos)
        n = fields[20]
        _require(n <= 2, 'bad PBDMA count')
        entries.append(dict(descriptor=f'{fields[0]:08x}', rm_engine=fields[2],
                            runlist=fields[3], host_driven_word=fields[12],
                            pbdma_ids=list(fields[16:16+n]), fault_ids=list(fields[18:18+n])))
    complete = base == 0 and not more
    record.update(base=base, more=bool(more), complete_table=complete, entries=entries)
    if complete and record['source'] == 'wire':
        record['rm_runlists'] = _routes(entries)
        for name, descriptor in _VIDEO.items():
            found = [e for e in entries if e['descriptor'] == f'{descriptor:08x}']
            _require(len(found) <= 1, 'duplicate video descriptor')
            record['video'][name] = ('absent' if not found else
                                     'flag_set' if found[0]['host_driven_word'] else 'flag_clear')


def _finish(r, data):
    _require(len(data) == r['captured'], 'incomplete payload')
    r['payload_sha256'] = hashlib.sha256(data).hexdigest()
    if r['command'] == _FIFO:
        r.update(complete_table=False, video=dict.fromkeys(_VIDEO, 'unknown'), rm_runlists=_routes())
    if not data or r['truncated']:
        return
    if r['command'] == _FIFO:
        _fifo(data, r)
    elif r['command'] == _FALCON:
        _require(r['bytes'] == 1284 and len(data) >= 4 and len(data) == 4 + 20*r['count']
                 and struct.unpack_from('<I', data)[0] == r['count'] <= 64, 'invalid Falcon list')
        r['descriptors'] = [f'{struct.unpack_from("<I", data, pos)[0]:08x}'
                            for pos in range(4, len(data), 20)]
    elif r['command'] == '20800a2a':
        _require(len(data) == r['bytes'] == 3712, 'invalid GR table')
        # The physical slot and the reported field index need not agree.
        r['gr_fields'] = [
            dict(engine=offset//58, slot=offset%58, index=index, name=_GR_FIELDS[index], value=value)
            for offset, (index, value) in enumerate(struct.iter_unpack('<II', data))
            if index in _GR_FIELDS]
        r['rt_counts'] = [f['value'] for f in r['gr_fields'] if f['index'] == 0x22]


def analyze(path):
    """Keep individual records separate, even across adjacent calls on the same GPU."""
    with path.open('rb') as source:
        raw = source.read(16*1024*1024+1)
    _require(len(raw) <= 16*1024*1024, 'log exceeds 16 MiB')
    active, seen, records = {}, set(), []
    for line in raw.splitlines():
        if b'HWTGSP1' not in line:
            continue
        _require(line.count(b'HWTGSP1 ') == 1, 'invalid HWTGSP1 prefix')
        match = _HEAD.fullmatch(line.split(b'HWTGSP1 ', 1)[1].decode('ascii'))
        _require(match, 'malformed HWTGSP1 line')
        kind, gpu, cmd, seq, body = match.groups()
        key = int(gpu), cmd, int(seq)
        _require(key[0] < 32 and cmd in _COMMANDS and (cmd == _FIFO or key[2] <= 3), 'unknown record')
        if kind == 'BEGIN':
            _require(key not in seen, 'duplicate BEGIN or multiple driver loads')
            seen.add(key)
            record = dict(gpu=key[0], command=cmd, sequence=key[2], **_start(body))
            records.append(record)
            active[key] = record, bytearray()
        else:
            _require(key in active, 'missing BEGIN')
            record, payload = active[key]
            if kind == 'DATA':
                _append(body, record['captured'], payload)
            else:
                _require(body == f"captured={record['captured']}", 'invalid END')
                _finish(record, payload)
                del active[key]
    _require(records and not active, 'no records or unfinished log')
    return dict(schema='nvhw.gsp-import.v1', log_sha256=hashlib.sha256(raw).hexdigest(),
                records=records, codec_execution='not_measured')
