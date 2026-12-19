import hashlib
from pathlib import Path
import struct
import tempfile
import unittest

from nvhw_observer.gsp_import import analyze


def row(desc, flag, engine=0, runlist=0):
    data = [0]*21
    data[2], data[3] = engine, runlist
    data[0], data[12], data[16], data[18], data[20] = desc, flag, 2, 14, 1
    return struct.pack('<21I16s', *data, b'TEST')


def log(payload, cmd='20801112', size=3212, count=1, source=1, rc=0):
    header = f'gpu=0 cmd={cmd} seq=1'
    lines = [f'HWTGSP1 BEGIN {header} source={source} transfer=00000000 handler={rc:08x} '
             f'serialized=0 bytes={size} captured={len(payload)} count={count} truncated=0 invalid=0']
    for pos in range(0, len(payload), 32):
        chunk = payload[pos:pos+32]
        words = struct.unpack('<8I', chunk.ljust(32, b'\0'))
        lines.append(f'HWTGSP1 DATA {header} off={pos} n={len(chunk)} ' +
                     ' '.join(f'{x:08x}' for x in words))
    lines.append(f'HWTGSP1 END {header} captured={len(payload)}')
    return lines


class Imports(unittest.TestCase):
    def read(self, lines):
        with tempfile.TemporaryDirectory() as folder:
            f = Path(folder)/'test.txt'
            f.write_text('\n'.join('kernel: NVRM: hwtGspObserve: '+s for s in lines))
            report = analyze(f)
            self.assertEqual(report['codec_execution'], 'not_measured')
            return report['records']

    def fifo(self, base=0, more=0):
        return struct.pack('<III', base, 1, more)+row(0x8f99e100, 0)

    def test_distinguish_clear_from_absent(self):
        data = self.fifo()
        r, = self.read(log(data))
        self.assertEqual(r['payload_sha256'], hashlib.sha256(data).hexdigest())
        self.assertEqual(r['video'], {'nvdec0': 'flag_clear', 'nvenc0': 'absent'})
        self.assertEqual(r['entries'][0]['fault_ids'], [14])
        self.assertEqual(r['entries'][0]['pbdma_ids'], [2])

    def test_interleaved_falcon_and_fifo(self):
        blob = struct.pack('<III', 0, 2, 0)+row(0x8f99e100, 1)+row(0xe97b6c00, 1)
        first = log(blob, count=2)
        second = log(struct.pack('<6I', 1, 0xf3d72200, 0, 0, 0, 0), '208001b0', 1284)
        a, b = self.read(first[:2]+second+first[2:])
        self.assertEqual(a['video'], dict(nvdec0='flag_set', nvenc0='flag_set'))
        self.assertEqual(b['descriptors'], ['f3d72200'])

    def test_unknown_if_unqualified(self):
        for lines in [log(self.fifo(), source=2), log(self.fifo(32)), log(self.fifo(more=1)),
                      log(b'', count=0, rc=27), log(b'', count=0)]:
            r, = self.read(lines)
            self.assertEqual(r['video'], dict(nvdec0='unknown', nvenc0='unknown'))
        status, = self.read(log(b'', count=0, rc=27))
        self.assertEqual(status['handler'], 27)
        self.assertNotIn('entries', status)

    def test_detect_lost_mixed_and_corrupt_lines(self):
        lines = log(self.fifo())
        for part in ([], lines[1:], lines[:-1], lines[:2]+lines[3:], lines+lines,
                     lines+[lines[1]], lines[:1]+[lines[1]]+lines[1:]):
            with self.assertRaises(ValueError):
                self.read(part)
        for old, new in [('bytes=3212', 'bytes=3211'), ('count=1', 'count=2'),
                         ('off=32', 'off=33'), ('source=1', 'source=1 source=2'),
                         ('handler=00000000', 'handler=0000001b'), ('n=32 ', 'n=31 ')]:
            with self.assertRaises(ValueError):
                self.read([x.replace(old, new) for x in lines])

    def test_reject_bad_page_and_duplicate_video(self):
        for data in [self.fifo(3), self.fifo(more=2), self.fifo(256), self.fifo()[:-1]]:
            with self.assertRaises(ValueError):
                self.read(log(data))
        with self.assertRaises(ValueError):
            self.read(log(struct.pack('<III', 0, 2, 0)+row(0x8f99e100, 0)*2, count=2))

    def test_runlist_zero_and_missing_are_different(self):
        data = struct.pack('<III', 0, 3, 0) + row(0, 1, 1, 0) + row(0, 1, 11, 8) + row(0, 1, 19, 1)
        r, = self.read(log(data, count=3))
        routes = r['rm_runlists']
        self.assertEqual(routes['gr0'], dict(rm_engine=1, status='observed', runlist=0))
        self.assertEqual(routes['ce2']['runlist'], 8)
        self.assertEqual(routes['nvdec0'], dict(rm_engine=29, status='absent', runlist=None))

    def test_type_and_owner_flag_independent(self):
        rows = row(0x8f99e100, 0, 29, 1) + row(0xe97b6c00, 1, 37, 2)
        r, = self.read(log(struct.pack('<III', 0, 2, 0)+rows, count=2))
        self.assertEqual(r['video']['nvdec0'], 'flag_clear')
        self.assertEqual([r['rm_runlists'][k]['runlist'] for k in ('nvdec0', 'nvenc0')], [1, 2])

    def test_do_not_collapse_invalid_or_duplicate_routes(self):
        rows = row(0, 1, 29, 1) + row(1, 1, 29, 2) + row(2, 1, 37, 0xffffffff)
        r, = self.read(log(struct.pack('<III', 0, 3, 0)+rows, count=3))
        for name, status in [('nvdec0', 'ambiguous'), ('nvenc0', 'invalid')]:
            self.assertEqual(r['rm_runlists'][name]['status'], status)
            self.assertIsNone(r['rm_runlists'][name]['runlist'])

    def test_incomplete_routes_unknown(self):
        for lines in (log(self.fifo(more=1)), log(self.fifo(), source=2), log(b'', count=0, rc=27)):
            r, = self.read(lines)
            self.assertTrue(all(v['status'] == 'unknown' for v in r['rm_runlists'].values()))

    def test_gr_index_is_not_slot_or_engine(self):
        page = bytearray(3712)
        struct.pack_into('<II', page, 8*34, 7, 5)
        struct.pack_into('<II', page, 8*(58+7), 34, 0)
        struct.pack_into('<II', page, 8*(58+9), 34, 4)
        r, = self.read(log(page, '20800a2a', 3712, 0))
        self.assertEqual(r['gr_fields'], [
            dict(engine=0, slot=34, index=7, name='shader_pipe_count', value=5),
            dict(engine=1, slot=7, index=34, name='rt_core_count', value=0),
            dict(engine=1, slot=9, index=34, name='rt_core_count', value=4)])
        self.assertEqual(r['rt_counts'], [0, 4])

    def test_gr_missing_is_not_zero(self):
        r, = self.read(log(bytes(3712), '20800a2a', 3712, 0))
        self.assertEqual(r['gr_fields'], [])
        self.assertEqual(r['rt_counts'], [])
        failed, = self.read(log(b'', '20800a2a', 3712, 0, rc=86))
        self.assertNotIn('gr_fields', failed)
        with self.assertRaises(ValueError):
            self.read(log(bytes(12), '20800a2a', 12, 0))

    def test_ordinary_log_does_not_claim_absence(self):
        with self.assertRaises(ValueError):
            self.read(['ordinary kernel message'])
        r, = self.read(log(b'', '00801b02', 12, 0, rc=86))
        self.assertEqual(r['handler'], 86)
        self.assertNotIn('video', r)
