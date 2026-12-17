import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

from nvhw_observer.__main__ import main
from nvhw_observer import h264


class VideoTests(unittest.TestCase):
    bdf = '0000:02:00.0'
    uuid = 'GPU-12345678-1234-1234-1234-123456789abc'
    frames = b''.join(bytes([i]) * h264.FRAME_BYTES for i in range(4))

    def routes(self, bdf):
        ok = dict(os_error=0, rm_status=0)
        rows = {}
        for key, kind in (('gr0', 1), ('ce2', 11), ('nvdec0', 19), ('nvenc0', 27)):
            listed = kind in (1, 11)
            route = dict(ok, raw_runlist_id=0, runlist_id=0) if listed else None
            rows[key] = dict(nv2080_type=kind, listed=listed, route=route,
                             classes=dict(ok, count=int(listed)))
        return {'schema': 'nvhw.codec-routes.v1', 'bdf': bdf,
                'engine_list': dict(ok, nv2080_types=[1, 11]), 'engines': rows}

    def extended_routes(self):
        data = self.routes(self.bdf)
        data['pcie'] = {key: dict(index=index, os_error=0, rm_status=0, data=0)
                        for key, index in h264.PCIE_FIELDS.items()}
        for prefix, ids in (('nvdec', range(19, 27)), ('nvenc', [27, 28, 29, 63])):
            for i, kind in enumerate(ids):
                data['engines'][prefix+str(i)] = dict(nv2080_type=kind, listed=False, route=None,
                    classes=dict(os_error=0, rm_status=0, count=0))
        for row in data['engines'].values():
            row['fault_source'] = (dict(os_error=0, rm_status=0, id=0) if row['listed']
                                   else dict(os_error=0, rm_status=87, id=None))
        data['engines']['sec2'] = dict(nv2080_type=38, listed=False, route=None,
            classes=dict(os_error=0, rm_status=0, count=0),
            fault_source=dict(os_error=0, rm_status=0, id=14))
        return data

    def test_unlisted_engine_can_have_a_fault_mapping(self):
        data = self.extended_routes()
        self.assertTrue(h264.validate_routes(data, self.bdf, extended=True))
        del data['engines']['sec2']
        with self.assertRaises(ValueError):
            h264.validate_routes(data, self.bdf, extended=True)

    def test_extended_routes_require_all_slots_and_sparse_nvenc_id(self):
        for case in ('missing', 'alias', 'status', 'slot', 'field', 'index', 'stale', 'legacy'):
            data = self.extended_routes()
            if case == 'missing':
                del data['engines']['nvdec7']
            elif case == 'alias':
                data['engines']['nvenc3']['nv2080_type'] = 30
            elif case == 'status':
                data['engines']['nvenc1']['fault_source']['id'] = 0
            elif case == 'slot':
                data['engines']['nvdec4']['listed'] = True
            elif case == 'field':
                data['pcie'].pop('root_caps')
            elif case == 'index':
                data['pcie']['gen_info']['index'] = 48
            elif case == 'stale':
                data['pcie']['gpu_caps']['rm_status'] = 86
            else:
                data = self.routes(self.bdf)
            with self.subTest(case=case), self.assertRaises(ValueError):
                h264.validate_routes(data, self.bdf, extended=True)

    def test_extended_zero_and_unavailable_are_distinct(self):
        data = self.extended_routes()
        data['pcie']['aslm'].update(os_error=1, rm_status=None, data=None)
        data['pcie']['board_gen_info'].update(rm_status=86, data=None)
        self.assertTrue(h264.validate_routes(data, self.bdf, extended=True))
        data['engines']['gr0']['fault_source']['id'] = False
        with self.assertRaises(ValueError):
            h264.validate_routes(data, self.bdf, extended=True)

    def test_extended_routes_need_helper(self):
        with self.assertRaisesRegex(ValueError, 'requires --rm-helper'):
            h264.run_h264(self.bdf, None, rm_extended=True)

    def test_incomplete_routes_and_invalid_zero(self):
        for change in ({'listed': False}, {'route': None}, {'nv2080_type': True},
                       {'classes': {}}, {'route': dict(os_error=0, rm_status=27,
                                                       raw_runlist_id=None, runlist_id=0)}):
            data = self.routes(self.bdf)
            data['engines']['gr0'].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                h264.validate_routes(data, self.bdf)
        data = self.routes(self.bdf)
        data['engines']['gr0']['route'].update(rm_status=27, raw_runlist_id=None, runlist_id=None)
        self.assertTrue(h264.validate_routes(data, self.bdf))
        data['engine_list']['nv2080_types'] = []
        with self.assertRaises(ValueError):
            h264.validate_routes(data, self.bdf)

    def test_guest_cuda_init_precedes_both_codecs(self):
        for codec, prefix in [('nvdec', 'cu->'), ('nvenc', 'dl_fn->cuda_dl->')]:
            row = {'status':'error', 'stderr': prefix+'cuCtxCreate(&ctx, 0, dev) failed -> CUDA_ERROR_UNKNOWN: unknown error'}
            self.assertEqual(h264.gpu_failure(row, codec), 'error')
            self.assertEqual(row['failure_point'], 'cuda_context_create')
            self.assertEqual(row['cuda_error'], 'CUDA_ERROR_UNKNOWN')

    def test_nvenc_api_mismatch_is_before_session_open(self):
        step = {'status': 'error', 'stderr': 'Driver does not support the required nvenc API version. '
                                            'Required: 13.1 Found: 13.0'}
        self.assertEqual(h264.gpu_failure(step, 'nvenc'), 'error')
        self.assertEqual(step['failure_point'], 'nvenc_api_version')
        self.assertEqual((step['required_api'], step['available_api']), ('13.1', '13.0'))
        self.assertNotIn('nvenc_status', step)

    def run_stages(self, failure=None, helper=False, extended=False):
        seen = []

        def invoke(argv, cwd, env):
            name = argv[0] if argv[0] != 'ffmpeg' else argv[-1]
            seen.append(name)
            if name == 'ffprobe':
                return {'status': 'ok'}, '{"streams":[{"width":640,"height":480,"pix_fmt":"yuv420p"}]}'
            if name == 'nvidia-smi':
                if failure == 'driver':
                    return {'status': 'error', 'exit': 6}, 'No devices were found'
                return {'status': 'ok'}, '00000000:02:00.0, ' + self.uuid
            if name == '/tools/codec-routes':
                self.assertEqual(argv[1], self.bdf)
                self.assertEqual(argv[2:], ['--extended'] if extended else [])
                bdf = '0000:03:00.0' if failure == 'wrong_routes' else self.bdf
                routes = self.extended_routes() if extended and failure != 'old_helper' else self.routes(bdf)
                if failure == 'empty_rows':
                    routes['engines'] = dict.fromkeys(routes['engines'], {})
                return {'status': 'ok'}, json.dumps(routes)
            if name != 'reference.yuv':
                self.assertEqual(env['CUDA_VISIBLE_DEVICES'], self.uuid)
            if name == 'decoded.yuv' and failure == 'decode':
                return {'status': 'error', 'exit': 234, 'stderr': 'Codec h264_cuvid is not supported.'}, ''
            if name == 'encoded.h264':
                (cwd / name).write_bytes(b'encoded')
                if failure == 'partial_encode':
                    return {'status': 'error', 'exit': 187,
                            'stderr': 'OpenEncodeSessionEx failed: unsupported device (2)'}, ''
            elif name == 'readback.yuv' and failure == 'pixels':
                (cwd / name).write_bytes(bytes(len(self.frames)))
            else:
                (cwd / name).write_bytes(self.frames)
            return {'status': 'ok', 'exit': 0}, ''

        with tempfile.TemporaryDirectory() as tmp:
            sample = Path(tmp) / 'sample.h264'
            sample.write_bytes(b'input')
            with patch.object(h264, 'invoke', side_effect=invoke):
                return h264.run_h264(self.bdf, sample, '/tools/codec-routes' if helper else None,
                                     rm_extended=extended), seen

    def test_extended_routes_do_not_gate_frames(self):
        for failure, expected in ((None, 'ok'), ('old_helper', 'error')):
            report, _ = self.run_stages(failure, helper=True, extended=True)
            self.assertEqual(report['stages']['rm_routes']['status'], expected)
            self.assertEqual([r['status'] for r in report['functional_results'].values()], ['pass', 'pass'])

    def test_bdf_unique_and_exact(self):
        for addr in (self.bdf, '00000000:02:00.0'):
            self.assertEqual(h264.target_uuid(f'{addr}, {self.uuid}', self.bdf), self.uuid)
        for output in ('', f'00000001:02:00.0, {self.uuid}', f'{self.bdf}, N/A',
                       f'{self.bdf}, {self.uuid}\n{self.bdf}, {self.uuid}'):
            with self.assertRaises(ValueError):
                h264.target_uuid(output, self.bdf)

    def test_missing_driver_handle_records_no_codec_attempts(self):
        report, seen = self.run_stages('driver')
        self.assertFalse(report['target_verified'])
        self.assertEqual(seen[-1], 'nvidia-smi')
        self.assertEqual(report['stages']['driver_identity']['exit'], 6)
        self.assertTrue(all(r['status'] == 'not_measured' for r in report['functional_results'].values()))

    def test_success_requires_actual_output_for_both_paths(self):
        report, seen = self.run_stages()
        self.assertTrue(report['target_verified'])
        self.assertEqual(seen[-1], 'readback.yuv')
        self.assertEqual(report['stages']['cpu_reference']['distinct_frames'], 4)
        self.assertEqual(report['stages']['cuvid']['output_bytes'], len(self.frames))
        self.assertEqual(report['stages']['nvenc']['output_bytes'], len(b'encoded'))
        self.assertEqual(report['stages']['nvenc']['sha256'], hashlib.sha256(b'encoded').hexdigest())
        hashes = [hashlib.sha256(self.frames[i:i + h264.FRAME_BYTES]).hexdigest()
                  for i in range(0, len(self.frames), h264.FRAME_BYTES)]
        self.assertEqual(report['stages']['cpu_reference']['frame_sha256'], hashes)
        self.assertEqual(report['stages']['nvenc_readback']['output_bytes'], len(self.frames))
        for result in report['functional_results'].values():
            self.assertEqual(result['status'], 'pass')
            self.assertEqual(len(result['frames']), 4)
            self.assertEqual([frame['sha256'] for frame in result['frames']], hashes)

    def test_routes_require_selected_gpu_and_do_not_gate_video(self):
        for failure, status in ((None, 'ok'), ('wrong_routes', 'error'), ('empty_rows', 'error')):
            report, seen = self.run_stages(failure, helper=True)
            self.assertLess(seen.index('/tools/codec-routes'), seen.index('decoded.yuv'))
            step = report['stages']['rm_routes']
            self.assertEqual(step['status'], status)
            self.assertEqual('observation' in step, status == 'ok')
            self.assertEqual([r['status'] for r in report['functional_results'].values()], ['pass', 'pass'])

    def test_decoder_rejection_still_allows_independent_encoder(self):
        report, _ = self.run_stages('decode')
        self.assertEqual(report['functional_results']['nvdec']['status'], 'unsupported')
        self.assertEqual(report['functional_results']['nvenc']['status'], 'pass')
        self.assertEqual(report['stages']['cuvid']['failure_point'], 'cuvid_codec_support')
        self.assertEqual(report['stages']['cuvid']['output_bytes'], 0)

    def test_partial_bitstream_from_failed_encode_never_passes(self):
        report, seen = self.run_stages('partial_encode')
        self.assertEqual(report['functional_results']['nvdec']['status'], 'pass')
        self.assertEqual(report['functional_results']['nvenc']['status'], 'unsupported')
        step = report['stages']['nvenc']
        self.assertEqual((step['failure_point'], step['nvenc_status'], step['output_bytes']),
                         ('nvenc_session_open', 2, len(b'encoded')))
        self.assertNotIn('readback.yuv', seen)

    def test_wrong_pixels_or_partial_frame_cannot_pass(self):
        report, _ = self.run_stages('pixels')
        self.assertEqual(report['functional_results']['nvenc']['status'], 'error')
        self.assertEqual(report['stages']['nvenc_readback']['failure_point'], 'frame_validation')
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / 'partial'
            file.write_bytes(self.frames[:-1])
            self.assertEqual(h264.compare_frames(file, self.frames, 1, 1)['status'], 'error')

    def test_readback_must_match_the_expected_frame_order(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / 'readback'
            with patch.object(h264, 'FRAME_BYTES', 4):
                def compare(expected, actual):
                    file.write_bytes(b''.join(bytes([v]) * 4 for v in actual))
                    reference = b''.join(bytes([v]) * 4 for v in expected)
                    return h264.compare_frames(file, reference, 4, 1)

                for actual, indices in (([0, 0, 2, 3], [1]), ([0, 2, 1, 3], [1, 2])):
                    result = compare([0, 1, 2, 3], actual)
                    self.assertEqual((result['status'], result['ambiguous_frames']), ('error', indices))
                self.assertEqual(compare([0, 2, 8, 12], [0, 1, 8, 12])['status'], 'error')
                self.assertEqual(compare([0, 4, 8, 12], [1, 3, 7, 13])['status'], 'pass')

    def test_distinct_timeout_missing_plugin_and_driver_rejection(self):
        for codec, message, status in (
            ('nvenc', 'OpenEncodeSessionEx failed: unsupported device (2)', 'unsupported'),
            ('nvdec', 'Unknown decoder: h264_cuvid', 'not_measured'),
            ('nvenc', 'Cannot load libnvidia-encode.so.1', 'error'),
            ('nvdec', 'Other error', 'error'),
            ('nvdec', 'CUDA_ERROR_NO_DEVICE\nCodec h264_cuvid is not supported.', 'error')):
            self.assertEqual(h264.gpu_failure({'status': 'error', 'stderr': message}, codec), status)
        self.assertEqual(h264.gpu_failure({'status': 'timeout'}, 'nvdec'), 'timeout')

    def test_failure_point_follows_specific_driver_error(self):
        for codec, message, status, boundary in (
            ('nvdec', 'cuvidCreateDecoder failed -> CUDA_ERROR_NOT_SUPPORTED', 'unsupported', 'cuvid_decoder_create'),
            ('nvdec', 'CUDA_ERROR_NO_DEVICE\nCodec h264_cuvid is not supported.', 'error', 'unknown'),
            ('nvenc', 'OpenEncodeSessionEx failed: out of memory (10)', 'error', 'nvenc_session_open'),
            ('nvenc', 'Unknown encoder h264_nvenc', 'not_measured', 'ffmpeg_codec_lookup')):
            step = {'status': 'error', 'stderr': message}
            self.assertEqual(h264.gpu_failure(step, codec), status)
            self.assertEqual(step['failure_point'], boundary)

    def test_cli_preserves_output_and_records_invalid_input(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / 'evidence'
            args = ['test-h264', '--bdf', self.bdf, '--sample', str(out.parent / 'missing'), '--output', str(out)]
            self.assertEqual(main(args), 2)
            saved = out.read_bytes()
            self.assertEqual(json.loads(saved)['stages']['sample']['status'], 'error')
            with patch.object(h264, 'run_h264') as worker, redirect_stderr(io.StringIO()):
                self.assertEqual(main(args), 2)
                worker.assert_not_called()
            self.assertEqual(out.read_bytes(), saved)
