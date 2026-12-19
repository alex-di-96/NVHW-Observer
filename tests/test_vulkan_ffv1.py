import unittest
from nvhw_observer.vulkan_ffv1 import FRAME_BYTES, Y_BYTES, compare, evidence, frames


class VideoCompute(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.input = frames()
        cls.log = 'Device 0 selected: NVIDIA Test GPU (discrete) (0x1e09)\nShader linked\npixfmt:vulkan'

    def test_distinct_exact_frames(self):
        self.assertEqual(len(self.input), 4 * FRAME_BYTES)
        self.assertEqual(compare(self.input, self.input)['status'], 'pass')
        same = self.input[:FRAME_BYTES] * 4
        self.assertEqual(compare(same, same)['status'], 'mismatch')
        self.assertEqual(compare(same, same)['distinct_frames'], 1)

    def test_plane_edges_on_different_frames(self):
        for plane, offset in [('Y', Y_BYTES - 1), ('U', Y_BYTES),
                              ('U', Y_BYTES * 5 // 4 - 1), ('V', Y_BYTES * 5 // 4)]:
            with self.subTest(plane=plane, offset=offset):
                raw = bytearray(self.input)
                raw[2 * FRAME_BYTES + offset] ^= 1
                result = compare(raw, self.input)
                self.assertEqual(result['status'], 'mismatch')
                self.assertEqual(result['matching_frames'], [True, True, False, True])
                self.assertEqual(result['matching_planes'], {
                    name: [True, True, name != plane, True] for name in 'YUV'})

    def test_swapped_chroma_keeps_luma(self):
        raw = bytearray(self.input)
        middle = Y_BYTES * 5 // 4
        raw[Y_BYTES:FRAME_BYTES] = raw[middle:FRAME_BYTES] + raw[Y_BYTES:middle]
        result = compare(raw, self.input)
        self.assertEqual(result['matching_planes']['Y'], [True] * 4)
        self.assertEqual(result['matching_planes']['U'], [False, True, True, True])
        self.assertEqual(result['matching_planes']['V'], [False, True, True, True])
        self.assertEqual(result['status'], 'mismatch')

    def test_chroma_corruption_and_short_reads(self):
        bad = bytearray(self.input)
        bad[FRAME_BYTES-1] ^= 1
        result = compare(bytes(bad), self.input)
        self.assertEqual(result['matching_frames'], [False, True, True, True])
        self.assertEqual(result['status'], 'mismatch')
        self.assertEqual(compare(self.input[:-1], self.input)['status'], 'bad_length')

    def test_identity_and_multiple_selections(self):
        self.assertEqual(evidence(self.log, 0x1e09, 'decode'), 'verified')
        for log in ('', self.log+'\n'+self.log, self.log.replace('NVIDIA', 'Other')):
            self.assertEqual(evidence(log, 0x1e09, 'decode'), 'unverified_device')
        self.assertEqual(evidence(self.log, 0x248a, 'decode'), 'unverified_device')

    def test_no_software_fallback_or_wrong_direction(self):
        self.assertEqual(evidence(self.log, 0x1e09, 'encode'), 'unverified_compute')
        for log in [self.log.replace('Shader linked', ''), self.log.replace('vulkan', 'yuv420p'),
                    self.log + '\nFailed setup for format vulkan']:
            self.assertEqual(evidence(log, 0x1e09, 'decode'), 'unverified_compute')
        log = self.log.replace('pixfmt:vulkan', 'with ffv1_vulkan encoder')
        self.assertEqual(evidence(log, 0x1e09, 'encode'), 'verified')
