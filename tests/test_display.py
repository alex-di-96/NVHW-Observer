import ctypes as c
import errno
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from nvhw_observer import display as d
from nvhw_observer.__main__ import main


def resources(*ids):
    row = d.Resources()
    row.count_crtcs = len(ids)
    row.crtcs = (c.c_uint32 * len(ids))(*ids)
    return c.pointer(row)


class DisplayTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_successful_zero_is_a_measurement(self):
        lib = Mock()
        lib.drmModeGetResources.return_value = resources()
        got = d.read_kms(lib, 4)
        self.assertEqual(got['counts'], dict(crtcs=0, connectors=0, encoders=0))
        self.assertEqual(got['modes'], [])
        self.assertEqual(lib.drmModeFreeResources.call_count, 2)

    def test_missing_or_inaccessible_is_unknown(self):
        with patch.object(d, 'library', return_value=Mock()):
            self.assertTrue(d.collect(self.root, self.root)['errors'])
            (self.root/'card8').mkdir()
            (self.root/'card8-HDMI-A-1').mkdir()
            (self.root/'renderD128').mkdir()
            report = d.collect(self.root, self.root)
            self.assertEqual(report['errors'], ['card8'])
            self.assertIsNone(report['devices'][0]['kms'])
            self.assertEqual(report['devices'][0]['error']['phase'], 'identity')

    def test_failed_query_not_counted_as_zero(self):
        def fail(fd):
            c.set_errno(errno.EACCES)
            return c.POINTER(d.Resources)()
        lib = Mock()
        lib.drmModeGetResources.side_effect = fail
        with self.assertRaises(PermissionError):
            d.read_kms(lib, 3)
        lib.drmModeFreeResources.assert_not_called()

    def test_configured_mode_and_unused_controller(self):
        lib = Mock()
        lib.drmModeGetResources.return_value = resources(12, 13)
        lib.drmModeGetCrtc.side_effect = [c.pointer(d.Crtc(crtc_id=12, mode_valid=1, width=1920, height=1080)),
                                          c.pointer(d.Crtc(crtc_id=13, mode_valid=0, width=99, height=44))]
        got = d.read_kms(lib, 3)
        self.assertEqual([row['size'] for row in got['modes']], [[1920, 1080], None])
        self.assertEqual(lib.drmModeFreeCrtc.call_count, 2)

    def test_reject_changed_geometry_or_resource_ids(self):
        for after in [resources(8), resources()]:
            lib = Mock()
            after.contents.max_height = 1080
            lib.drmModeGetResources.side_effect = [resources(), after]
            with self.assertRaises(ValueError):
                d.read_kms(lib, 2)
            self.assertEqual(lib.drmModeFreeResources.call_count, 2)

    def test_reject_null_pointer_duplicate_and_excess(self):
        for row in (d.Resources(count_crtcs=1), d.Resources(count_crtcs=-1),
                    d.Resources(count_crtcs=100000), resources(9, 9).contents):
            with self.assertRaises(ValueError):
                d.ids(row, 'crtcs')

    def test_wrong_node_never_queried(self):
        node = self.root/'card1'
        node.mkdir()
        device = self.root/'0000:01:00.0'
        device.mkdir()
        (node/'device').symlink_to(device)
        (node/'dev').write_text('226:1')
        dev = self.root/'dev'
        dev.mkdir()
        (dev/'card1').touch()
        lib = Mock()
        row = d.inspect_node(node, dev, lib)
        self.assertEqual(row['error']['phase'], 'node')
        self.assertIsNone(row['kms'])
        lib.drmModeGetResources.assert_not_called()

    def test_cli_failure_preserves_report(self):
        out = self.root/'report.json'
        with patch.object(d, 'collect', return_value=dict(errors=['card1'], devices=[])):
            self.assertEqual(main(['inspect-display', '--output', str(out)]), 2)
        self.assertEqual(json.loads(out.read_bytes())['errors'], ['card1'])
