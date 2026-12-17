from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from nvhw_observer.__main__ import main
from nvhw_observer.codec_top import REFERENCE_PROFILES, decode, match_linux_capture, parse
from nvhw_observer.profiles import identify


RUN = "abcdef01" * 4


def fixture():
    words = [3, 0x80084001, 0x43, 0x801c8001, 0x3b] + [0] * 59
    rows = ["NVHW_DISPLAY v=1 pci=1C0210DE sub=1C0210DE connect=0",
            "candidate pci=1C0210DE sub=1C0210DE bdf=0000:01:00.0 rom_bytes=0",
            "selection matches=1 usable=1 status=0", "phase=before",
            f"top_run id={RUN} phase=uefi_before_os", "top_command status=0 value=0003",
            "top_bar0 bytes=1000000", "top_boot0 status=0 value=136000A1"]
    rows += [f"top_word index={i} offset={0x22700+4*i:08x} status=0 value={w:08x}"
             for i, w in enumerate(words)]
    return ("\n".join(rows+["top_end status=0", "phase=after", "END selection=0 before=0 after=0"])+"\n").encode()


def ampere_fixture(words):
    cfg = (len(words) << 20) | 0x30042
    header = fixture().decode().split("top_word ")[0].replace("1C0210DE", "248A10DE").replace("136000A1", "174000A1")
    rows = [f"top2_cfg phase=before offset=000224fc status=0 value={cfg:08x}"]
    rows.extend(f"top2_word index={i} offset={0x22800+4*i:08x} status=0 value={word:08x}" for i, word in enumerate(words))
    rows += [f"top2_cfg phase=after offset=000224fc status=0 value={cfg:08x}", "top_end status=0",
             "phase=after", "END selection=0 before=0 after=0"]
    return (header + "\n".join(rows) + "\n").encode()


class AmpereTopTests(unittest.TestCase):
    graphics = [0, 0x80000001, 0x80400003, 0x100401]

    def test_unavailable_table_does_not_suppress_good_frames(self):
        bdf = '0000:01:00.0'
        identity = dict(vendor='10de', device='248a', subsystem_vendor='10de', subsystem_device='248a')
        result = {name: {'status':'pass'} for name in ('nvdec','nvenc')}
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / 'GOP.LOG'
            for words, code in ((self.graphics, 0), (self.graphics+[0xffffffff], 2)):
                log.write_bytes(ampere_fixture(words))
                with redirect_stdout(io.StringIO()) as text:
                    self.assertEqual(main(['analyze-codec-top',str(log),'--profile','ga104-top',
                                           '--run-id',RUN]), code)
                data = json.loads(text.getvalue())
                self.assertEqual(data['nvdec'], None if code else [])
                ctx = ('boot-a', 'nvhw_run='+RUN, identity)
                record = dict(requested_bdf=bdf,pci_identity=identity,functional_results=result)
                with patch('nvhw_observer.h264.paired_context', return_value=ctx), \
                     patch('nvhw_observer.h264.run_h264', return_value=record), \
                     redirect_stdout(io.StringIO()) as text:
                    self.assertEqual(main(['test-h264','--bdf',bdf,'--sample','test.h264',
                                           '--uefi-top',str(log),'--top-profile','ga104-top']),code)
                pair = json.loads(text.getvalue())
                self.assertEqual(pair['functional_results'], result)
                self.assertEqual(pair['uefi_top'], data)

    def test_instances_and_padding(self):
        raw = ampere_fixture(self.graphics + [0, 0x90010004, 0, 0x8e000003, 0x1c8002, 0])
        report = parse(raw, RUN, "ga104-top")
        self.assertEqual(report["records"][0]["register_base"], 0x400000)
        self.assertEqual(report["records"][0]["runlist"], 0x100400)
        self.assertEqual(report["nvdec"][0]["instance"], 1)
        self.assertEqual(report["nvdec"][0]["register_base"], 0)
        self.assertEqual(report["codec_visibility"], {"nvenc0": "listed", "nvdec0": "absent_from_captured_table"})

    def test_absence_requires_complete_table_and_graphics_control(self):
        raw = ampere_fixture(self.graphics)
        self.assertEqual(parse(raw, RUN, "ga104-top")["nvenc"], [])
        for words in ([], [0] * 3, [0x94000002, 0], self.graphics + [0x90000001],
                      self.graphics + [0xffffffff], self.graphics + [0xbadf0456],
                      self.graphics + [0] * 509):
            with self.subTest(words=len(words)):
                report = parse(ampere_fixture(words), RUN, "ga104-top")
                self.assertIsNone(report["nvenc"])
                self.assertEqual(report["codec_visibility"]["nvdec0"], "unavailable")

    def test_invalid_acquisitions(self):
        raw = ampere_fixture(self.graphics)
        for before, after in [(b"value=0003", b"value=0001"), (b"174000A1", b"162000A1"),
                              (b"bytes=1000000", b"bytes=2280c"), (b"index=1", b"index=2"),
                              (b"00022808 status=0", b"00022808 status=7"),
                              (b"phase=after offset=000224fc status=0 value=004", b"phase=after offset=000224fc status=0 value=005"),
                              (b"top_end status=0", b"top_end status=8000000000000007")]:
            with self.subTest(before=before):
                self.assertIn(before, raw)
                self.assertEqual(parse(raw.replace(before, after), RUN, "ga104-top")["status"], "unavailable")

    def test_identity_and_single_boot_required(self):
        raw = ampere_fixture(self.graphics)
        ids = {"vendor": "10de", "device": "248a", "subsystem_vendor": "10de", "subsystem_device": "248a"}
        paired = match_linux_capture(raw, "ga104-top", "nvhw_run="+RUN, "0000:01:00.0", ids)
        self.assertEqual(paired["status"], "measured")
        for run, bdf, board in [(RUN, "0000:02:00.0", ids), ("0"*32, "0000:01:00.0", ids),
                                 (RUN, "0000:01:00.0", {**ids, "device": "1c02"})]:
            with self.subTest(run=run, bdf=bdf), self.assertRaises(ValueError):
                match_linux_capture(raw, "ga104-top", "nvhw_run="+run, bdf, board)
        with self.assertRaises(ValueError):
            parse(fixture(), RUN, "ga104-top")


class TopTests(unittest.TestCase):
    def test_missing_type_or_invalid_read_cannot_remove_a_decoder(self):
        complete = [3, 0x84289e3e, 0x80000043, 0x00084015] + [0]*60
        self.assertEqual(decode(complete)[1]['type'], 0x10)
        with self.assertRaises(ValueError):
            decode(complete[:3] + [0x8000003b] + complete[3:-1])
        for word in (0xbadf1301, 0xdec0ffee, 0xdece30fb, 0, 5):
            with self.subTest(word=hex(word)), self.assertRaises(ValueError):
                decode([3, 0x84289e3e, word, 0x00084015] + [0]*60)

    def test_reference_board_matching_and_passive_capture(self):
        for profile, (pci, sub, _) in REFERENCE_PROFILES.items():
            with self.subTest(profile=profile):
                raw = fixture().replace(b'1C0210DE sub=1C0210DE', f'{pci} sub={sub}'.encode())
                raw = raw.replace(b'136000A1', b'162000A1')
                identity = dict(vendor=pci[4:], device=pci[:4], subsystem_vendor=sub[4:], subsystem_device=sub[:4])
                self.assertEqual(identify(identity)['pci_candidates'], [profile])
                bdf = '0000:01:00.0'
                cmdline = 'quiet nvhw_run=' + RUN
                result = match_linux_capture(raw, profile, cmdline, bdf, identity)
                self.assertEqual((len(result['nvenc']), len(result['nvdec'])), (1, 1))
                for args in [(raw, cmdline, '0000:02:00.0', identity),
                             (raw, cmdline, bdf, dict(identity, subsystem_device='0000')),
                             (raw, cmdline, bdf, {}),
                             (raw, '', bdf, identity), (raw, cmdline.replace(RUN, 'e' * 32), bdf, identity),
                             (raw, f'nvhw_run={RUN} nvhw_run={RUN}', bdf, identity),
                             (raw, f'example="quoted nvhw_run={RUN} text"', bdf, identity),
                             (raw.replace(b'value=0003\n', b'value=0001\n'), cmdline, bdf, identity),
                             (raw.replace(b'top_command', b'top_window original=0003 status=0\ntop_command'), cmdline, bdf, identity),
                             (raw.replace(b'top_end', b'pbdma_word offset=00000200 status=0 value=00000000\npbdma_skip reason=fifo_disabled\ntop_end'), cmdline, bdf, identity)]:
                    with self.assertRaises(ValueError):
                        match_linux_capture(args[0], profile, *args[1:])
                for other in REFERENCE_PROFILES.keys() - {profile}:
                    with self.assertRaises(ValueError):
                        parse(raw, RUN, other)

    def test_paired_h264_records_actual_codec_outcomes(self):
        bdf = '0000:01:00.0'
        identity = dict(vendor='10de', device='1c02', subsystem_vendor='10de', subsystem_device='1c02')
        context = ('boot-a', 'nvhw_run=' + RUN, identity)
        results = {'nvenc': {'status': 'unsupported'}, 'nvdec': {'status': 'pass'}}
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / 'GOP.LOG'
            log.write_bytes(fixture())
            args = ['test-h264', '--bdf', bdf, '--sample', 'mock.h264', '--uefi-top', str(log)]
            with patch('nvhw_observer.h264.run_h264') as gpu, redirect_stderr(io.StringIO()):
                self.assertEqual(main(args), 2)
                with patch('nvhw_observer.h264.paired_context', return_value=('boot-a', '', identity)):
                    self.assertEqual(main(args + ['--top-profile', 'gp106']), 2)
                gpu.assert_not_called()
            report = {'requested_bdf': bdf, 'pci_identity': identity, 'functional_results': results}
            for after in (context, ('boot-b', context[1], identity),
                          (context[0], context[1], dict(identity, device='0000'))):
                with patch('nvhw_observer.h264.paired_context', side_effect=[context, after]), \
                     patch('nvhw_observer.h264.run_h264', return_value=dict(report)), \
                     redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
                    self.assertEqual(main(args + ['--top-profile', 'gp106']), 2)
                if after == context:
                    data = json.loads(out.getvalue())
                    self.assertEqual(data['functional_results'], results)
                    self.assertEqual(data['linux_boot_id'], context[0])
                    self.assertEqual(data['uefi_top']['run_id'], RUN)
                else:
                    data = json.loads(out.getvalue())
                    self.assertEqual(data['schema'], 'nvhw.h264.pair-error.v1')
                    self.assertNotIn('functional_results', data)

    def test_routing_validity_and_widths(self):
        # Upper bits set outside the respective fields must not leak into them.
        enum = 0x80000002 | (31 << 15) | (31 << 9)
        data = 0x1c8001 | (127 << 3)
        for intr in (0, 8):
            for reset in (0, 4):
                for fault in (0, 4):
                    words = [3, enum | intr | reset, 0x8000003b, data | fault] + [0] * 60
                    default = decode(words)[1]
                    expected = dict(default)
                    if intr:
                        expected['intr_bit'] = 31
                    if reset:
                        expected['reset_bit'] = 31
                    if fault:
                        expected['fault_id'] = 127
                    self.assertTrue({'fault_id', 'intr_bit', 'reset_bit'}.isdisjoint(default))
                    self.assertEqual(decode(words, routing=True)[1], expected)

    def test_zero_is_a_valid_route_and_records_are_independent(self):
        words = [3, 0x8000000e, 0x80000043, 5, 0x3b] + [0] * 59
        _, dec, enc = decode(words, routing=True)
        for key in ('fault_id', 'intr_bit', 'reset_bit'):
            self.assertEqual(dec[key], 0)
            self.assertNotIn(key, enc)

    def test_codec_bases(self):
        j = parse(fixture(), RUN, "gp106")
        self.assertEqual([r["register_base"] for r in j["nvdec"]], [0x84000])
        self.assertEqual([r["register_base"] for r in j["nvenc"]], [0x1c8000])

    def test_incomplete_or_invalid(self):
        raw = fixture()
        for bad in [raw.replace(b"index=17", b"index=18"),
                    raw.replace(b"value=00000043", b"value=ffffffff"),
                    raw.replace(b"22710 status=0", b"22710 status=1"),
                    raw.replace(b"value=136000A1", b"value=162000A1"),
                    raw.replace(b"value=00000003", b"value=00000000"),
                    raw.replace(b"value=0003\n", b"value=0001\n"),
                    raw.replace(b"top_end status=0", b"top_end status=1")]:
            with self.subTest(), self.assertRaises(ValueError):
                parse(bad, RUN, "gp106")

    def test_foreign_run_and_board(self):
        for run_id, board in [(RUN, "tu102"), ("f"*32, "gp106")]:
            with self.assertRaises(ValueError):
                parse(fixture(), run_id, board)

    def test_valid_empty_codec_lists(self):
        raw = fixture().replace(b"value=00000043", b"value=0000004f").replace(b"value=0000003b", b"value=00000037")
        j = parse(raw, RUN, "gp106")
        self.assertEqual((j["nvdec"], j["nvenc"]), ([], []))

    def test_tu102_memory_window(self):
        raw = fixture().replace(b'pci=1C0210DE sub=1C0210DE', b'pci=1E0910DE sub=155410DE')
        raw = raw.replace(b'136000A1', b'162000A1').replace(
            b'top_command status=0 value=0003',
            b'top_window original=0000 status=0\ntop_window guards=0\n'
            b'top_window enabled=0002 status=0\ntop_command status=0 value=0002')
        raw = raw.replace(b'top_end status=0', b'top_restore original=0000 final=0000 write=0 read=0\ntop_end status=0')
        result = parse(raw, RUN, 'tu102')
        self.assertTrue(result['temporary_memory_enable'])
        self.assertEqual(result['original_pci_command'], 0)
        for bad in (raw.replace(b'final=0000', b'final=0002'), raw.replace(b'guards=0', b'guards=6'),
                    raw.replace(b'enabled=0002', b'enabled=0006'), raw.replace(b'write=0 read=0', b'write=0 read=1')):
            with self.assertRaises(ValueError):
                parse(bad, RUN, 'tu102')

    def test_tu102_pbdma_reads_and_skips(self):
        base = fixture().replace(b'1C0210DE', b'1E0910DE', 1).replace(b'sub=1C0210DE', b'sub=155410DE')
        base = base.replace(b'candidate pci=1C0210DE', b'candidate pci=1E0910DE').replace(b'136000A1', b'162000A1')
        def word(offset, value):
            return f"pbdma_word offset={offset:08x} status=0 value={value:08x}"
        def sample(rows, source=base):
            return source.replace(b'top_end', ('\n'.join(rows)+'\n').encode() + b'top_end')

        enabled = word(0x200, 0x100)
        cfg = word(0x2004, 0x200002)
        valid = [enabled, cfg, word(0x2390, 0), word(0x2394, 4), cfg, enabled]
        result = parse(sample(valid), RUN, "tu102-pbdma")
        self.assertEqual(result["pbdma"]["runlist_masks_by_pbdma"], [0, 4])
        self.assertEqual(parse(sample(valid), RUN, "tu102")["pbdma"], result["pbdma"])
        for rows, reason in (([word(0x200, 0), "pbdma_skip reason=fifo_disabled"], "fifo_disabled"),
                             ([enabled, word(0x2004, 17), "pbdma_skip reason=unqualified_count"], "unqualified_count")):
            with self.subTest(reason=reason):
                skipped = parse(sample(rows), RUN, "tu102-pbdma")["pbdma"]
                self.assertEqual((skipped["status"], skipped["reason"]), ("not_measured", reason))
                self.assertNotIn("runlist_masks_by_pbdma", skipped)
        for bad in (base, sample(valid[:-1]), sample([*valid[:-1], word(0x200,0)]),
                    sample(valid[:3] + [valid[2]] + valid[4:]), sample(valid, fixture()),
                    sample([*valid[:3], word(0x2394, 0xbadf1234), *valid[4:]]),
                    sample([enabled, cfg, "pbdma_skip reason=unqualified_count"]),
                    sample([enabled, word(0x2004, 0xffffffff)])):
            with self.subTest(bad=bad[-220:]), self.assertRaises(ValueError):
                parse(bad, RUN, "tu102-pbdma")

    def test_bsp_selector_preserves_valid_zero_and_transport_status(self):
        raw = fixture().replace(b"1C0210DE sub=1C0210DE", b"1E0910DE sub=155410DE")
        raw = raw.replace(b"136000A1", b"162000A1").replace(
            b"top_command ", b"top_window original=0003 status=0\ntop_command ")
        queues = b"pbdma_word offset=00000200 status=0 value=00000000\npbdma_skip reason=fifo_disabled\n"
        prefix = b"bsp_selector offset=00021644 "
        def sample(row):
            return raw.replace(b"top_end ", queues + row + b"top_end ")

        for value, bit in [(0, 0), (5, 1), (0xfffffffe, 0), (0xffffffff, None), (0xbadf0001, None),
                           (0xdec0ffee, None), (0xdece30fb, None)]:
            with self.subTest(value=value):
                row = prefix + f"status=0 value={value:08x}\n".encode()
                data = parse(sample(row), RUN, "tu102-codec")
                selector = data["bsp_selector"]
                self.assertEqual(data["pbdma"]["reason"], "fifo_disabled")
                self.assertEqual(selector["bit0"], bit)
                self.assertEqual(selector["raw_value"], value)
                self.assertEqual(selector["status"], "not_measured" if bit is None else "measured")
        row = prefix + b"status=8000000000000007 value=00000000\n"
        failed = parse(sample(row), RUN, "tu102-codec")["bsp_selector"]
        self.assertEqual(failed["efi_status"], 0x8000000000000007)
        self.assertEqual((failed["status"], failed["bit0"], failed["raw_value"]), ("not_measured", None, None))
        for bad in (sample(b""), sample(row*2), sample(row).replace(b"00021644", b"00021640"),
                    sample(row).replace(queues, b""), sample(row).replace(b"162000A1", b"136000A1"),
                    sample(row).replace(b"top_window original=0003 status=0\n", b"")):
            with self.subTest(bad=bad[-220:]), self.assertRaises(ValueError):
                parse(bad, RUN, "tu102-codec")
        with self.assertRaises(ValueError):
            parse(sample(row), RUN, "tu102-pbdma")

    def test_tu102_local_falcon_capture(self):
        raw = fixture().replace(b"1C0210DE sub=1C0210DE", b"1E0910DE sub=155410DE")
        raw = raw.replace(b"136000A1", b"162000A1").replace(
            b"top_command ", b"top_window original=0003 status=0\ntop_command ")
        prefix = ["pbdma_word offset=00000200 status=0 value=00000000", "pbdma_skip reason=fifo_disabled",
                  "bsp_selector offset=00021644 status=0 value=00000000"]

        def pair(name, base, version=6, cfg=0x100, status=0):
            rows = [f"falcon_begin engine={name} base={base:08x}"]
            for index in range(2):
                for offset, value in [(0x12c, version), (0x108, cfg)]:
                    rows.append(f"falcon_word sample={index} offset={base+offset:08x} status={status:x} value={value:08x}")
            return rows

        def capture(rows, size=b"1000000", profile="tu102-falcon"):
            log = raw.replace(b"top_end ", ("\n".join(prefix + rows) + "\n").encode() + b"top_end ")
            return parse(log.replace(b"bytes=1000000", b"bytes=" + size), RUN, profile)["local_falcons"]

        gsp, sec = pair("GSP", 0x110000), pair("SEC2", 0x840000)
        dec, enc = pair("NVDEC0", 0x830000), pair("NVENC0", 0x1c8000)
        controls = gsp + sec
        for version, status in [(0, 0), (0xbadf1234, 0), (0xbadf1301, 0),
                                (0xbadf13ff, 0), (0xbadf1301, 7)]:
            result = capture(controls + pair("NVDEC0", 0x830000, version=version, status=status) + enc)
            self.assertEqual(result["status"], "sampled")
            self.assertEqual(result["engines"]["nvdec0"]["status"], "inconclusive")
            self.assertEqual(result["engines"]["nvenc0"]["imem_bytes"], 65536)
            field = result["engines"]["nvdec0"]["samples"][0]["version"]
            self.assertEqual(field["raw"], None if status else version)
            self.assertEqual(field.get("r580_code_match"),
                             "FECS_PRI_FLOORSWEEP" if status == 0 and version >> 8 == 0xbadf13 else None)
        def status(phase, value=0, rc=0):
            return f"falcon_pri phase={phase} offset=00001100 status={rc:x} value={value:08x}"
        for name, rows in (("nvdec", dec), ("nvenc", enc)):
            profile = "tu102-pri-" + name
            head = [f"falcon_pri_target engine={name}0"]
            before = head + [status("before_controls")] + gsp + [status("after_gsp")] + sec + [status("after_sec2")]
            for value, rc, mask in ((0, 0, 0), (0x40000004, 0, 4), (14, 0, 14), (0xbadf1301, 0, None), (4, 7, None)):
                data = capture(before + rows + [status("after_codec", value, rc)], profile=profile)
                self.assertEqual(set(data["engines"]), {"gsp", "sec2", name+"0"})
                self.assertEqual(data["pbus_intr_0"][-1], {"phase":"after_codec", "efi_status":rc,
                                 "raw":value if not rc else None, "pending_mask":mask})
            skipped = capture(head + ["falcon_skip reason=bar_range"], b"84012f", profile)
            self.assertEqual(skipped["pbus_intr_0"], [])
            rejected = head + [status("before_controls")] + gsp + [status("after_gsp")]
            rejected += pair("SEC2", 0x840000, cfg=0) + [status("after_sec2"), "falcon_skip reason=controls"]
            self.assertEqual(capture(rejected, profile=profile)["status"], "controls_inconclusive")
            for malformed in (before + rows, before + rows + [status("after_gsp")], before + dec + enc,
                              before[1:] + rows + [status("after_codec")], rejected + rows):
                with self.assertRaises(ValueError):
                    capture(malformed, profile=profile)
            base = 0x830000 if name == "nvdec" else 0x1c8000
            fields = (("version", 0x12c), ("hwcfg", 0x108))
            for mode, other, order in (("address", "hwcfg", fields), ("hwcfg", "address", fields[::-1])):
                first_address = 0x80000001 | (base + order[0][1])
                snapshots = [f"fault_probe engine={name}0 base={base:08x}"]
                for phase, field in (("baseline", None), *order):
                    pending = 0 if field is None else 4
                    address = 0 if field is None else first_address
                    for register, value in ((0x1100, pending), (0x1140, 0), (0x9084, address),
                                            (0x9088, 0), (0x1100, pending)):
                        snapshots.append(f"fault_latch phase={phase} offset={register:08x} status=0 value={value:08x}")
                    if field is not None:
                        snapshots.append(f"fault_word field={phase} offset={base+field:08x} status=0 value=badf1301")
                data = capture(before + snapshots, profile=f"tu102-{mode}-{name}")
                baseline, first, second = data["fault_snapshots"]
                self.assertIsNone(baseline["recorded_offset"])
                self.assertEqual(first["recorded_offset"], first["requested_offset"])
                self.assertEqual(first["recorded_direction"], "read")
                self.assertEqual((first["pending_mask"], first["enabled_pending"]), (4, 0))
                self.assertEqual(second["recorded_offset"], first["requested_offset"])
                self.assertNotEqual(second["recorded_offset"], second["requested_offset"])
                self.assertEqual(second["registers"]["data"]["raw"], 0)
                self.assertEqual(second["codec_word"]["raw"], 0xbadf1301)
                with self.assertRaises(ValueError):
                    capture(before + snapshots, profile=f"tu102-{other}-{name}")
        bad_sec = pair("SEC2", 0x840000, cfg=0xffffffff)
        unstable = sec.copy()
        unstable[-1] = unstable[-1].replace("00000100", "00000080")
        for case in (bad_sec, unstable):
            self.assertEqual(capture(gsp + case + ["falcon_skip reason=controls"])["status"], "controls_inconclusive")
            with self.assertRaises(ValueError):
                capture(gsp + case + dec + enc)
        small = ["falcon_skip reason=bar_range"]
        self.assertEqual(capture(small, b"84012f")["reason"], "bar_range")
        for broken in (small, controls + dec[:-1] + enc, controls + enc + dec, controls + dec + enc + enc,
                       controls + ["falcon_skip reason=controls"], gsp + enc + dec + enc):
            with self.assertRaises(ValueError):
                capture(broken)
