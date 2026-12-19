"""Independent FFV1 v3 compute decode and encode checks for a single NVIDIA GPU."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from .functional import bdf_arg

Y_BYTES = 640 * 512
FRAME_BYTES = Y_BYTES * 3 // 2
_PLANES = {'Y': slice(0, Y_BYTES),
           'U': slice(Y_BYTES, Y_BYTES + Y_BYTES // 4),
           'V': slice(Y_BYTES + Y_BYTES // 4, FRAME_BYTES)}
N = 4


def frames():
    # Aligned 4:2:0 dimensions for FFV1 v3, with independent moving chroma planes.
    return b''.join(
        bytes(((x // 8 + y // 8 * 7 + n * 19 + plane * 13) % 220 + 16
               for y in range(h) for x in range(w)))
        for n in range(N) for plane, (w, h) in enumerate(((640, 512), (320, 256), (320, 256))))


def target(bdf):
    gpus = [d.name for d in Path('/proc/driver/nvidia/gpus').iterdir()]
    if gpus != [bdf]:
        raise ValueError('requires exactly one NVIDIA driver GPU at the requested PCI BDF')
    path = Path('/sys/bus/pci/devices') / bdf
    if int((path/'vendor').read_text(), 16) != 0x10de:
        raise ValueError('expected NVIDIA')
    return dict(bdf=bdf, device=int((path/'device').read_text(), 16),
                driver=Path('/sys/module/nvidia/version').read_text().strip(),
                boot=Path('/proc/sys/kernel/random/boot_id').read_text().strip())


def evidence(log, device, direction):
    found = re.findall(r'Device \d+ selected: NVIDIA [^\n]*\(0x([0-9a-fA-F]+)\)', log)
    if len(found) != 1 or int(found[0], 16) != device:
        return 'unverified_device'
    marker = 'pixfmt:vulkan' if direction == 'decode' else 'with ffv1_vulkan encoder'
    if marker not in log or 'Shader linked' not in log or 'Failed setup for format vulkan' in log:
        return 'unverified_compute'
    return 'verified'


def compare(raw, expected):
    if len(raw) != N * FRAME_BYTES or len(expected) != len(raw):
        return dict(status='bad_length', bytes=len(raw))

    def split(buf):
        view = memoryview(buf)
        return [view[i:i + FRAME_BYTES] for i in range(0, len(buf), FRAME_BYTES)]

    parts, reference = split(raw), split(expected)
    planes = {name: [a[region] == b[region] for a, b in zip(parts, reference)]
              for name, region in _PLANES.items()}
    matching = [all(row) for row in zip(*planes.values())]
    distinct = len({bytes(frame) for frame in parts})
    ok = all(matching) and distinct == N
    return dict(status='pass' if ok else 'mismatch', matching_frames=matching,
                matching_planes=planes, distinct_frames=distinct,
                frame_sha256=[hashlib.sha256(v).hexdigest() for v in parts])


def run(bdf, ffmpeg, reference, icd):
    identity = target(bdf_arg(bdf))
    binaries = [shutil.which(v) for v in (ffmpeg, reference)]
    if not all(binaries):
        raise ValueError('both FFmpeg executables must be available')
    vk, cpu = [str(Path(name).resolve()) for name in binaries]
    driver = str(icd.resolve(strict=True))
    env = dict(os.environ, VK_DRIVER_FILES=driver, VK_ICD_FILENAMES=driver, LC_ALL='C')
    raw = ['-f', 'rawvideo', '-video_size', '640x512', '-framerate', '4',
           '-pixel_format', 'yuv420p', '-i', 'source.yuv']
    opts = ['-level', '3', '-g', '1', '-slices', '16', '-coder', '1']
    read = ['-c:v', 'rawvideo', '-f', 'rawvideo']
    init = ['-noauto_conversion_filters', '-init_hw_device', 'vulkan=gpu:0', '-filter_hw_device', 'gpu']
    checks = {
        'decode': ([cpu, *raw, '-c:v', 'ffv1', *opts, 'cpu.mkv'],
                   [vk, *init, '-hwaccel', 'vulkan', '-hwaccel_device', 'gpu',
                    '-hwaccel_output_format', 'vulkan', '-c:v', 'ffv1', '-i', 'cpu.mkv',
                    '-vf', 'hwdownload,format=yuv420p', *read, 'decoded.yuv']),
        'encode': ([vk, *init, *raw, '-vf', 'hwupload', '-c:v', 'ffv1_vulkan', *opts, 'gpu.mkv'],
                   [cpu, '-hwaccel', 'none', '-c:v', 'ffv1', '-i', 'gpu.mkv', *read, 'verified.yuv'])
    }
    expected = frames()
    reports = {}
    with tempfile.TemporaryDirectory(prefix='nvhw-ffv1-') as folder:
        root = Path(folder)
        (root/'source.yuv').write_bytes(expected)
        for direction, pair in checks.items():
            compute_step = 1 if direction == 'decode' else 0
            for step, (binary, *args) in enumerate(pair):
                stage = 'write_stream' if step == 0 else 'read_stream'
                try:
                    proc = subprocess.run([binary, '-nostdin', '-hide_banner', '-loglevel', 'verbose',
                                           '-xerror', *args], cwd=root, env=env, timeout=60,
                                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                          stderr=subprocess.PIPE)
                except subprocess.TimeoutExpired:
                    reports[direction] = dict(status='timeout', stage=stage)
                    break
                log = proc.stderr.decode(errors='replace')
                if proc.returncode:
                    reports[direction] = dict(status='error', stage=stage, exit=proc.returncode,
                                              stderr=log[-3072:])
                    break
                if step == compute_step:
                    proof = evidence(log, identity['device'], direction)
                    if proof != 'verified':
                        reports[direction] = dict(status=proof, stage=stage)
                        break
            else:
                reports[direction] = compare((root/pair[1][-1]).read_bytes(), expected)
                reports[direction]['container_bytes'] = (root/pair[0][-1]).stat().st_size
    if identity != target(identity['bdf']):
        raise ValueError('GPU, boot or driver changed')
    return dict(schema='nvhw.ffv1-compute.v1', target=identity, ffv1=reports,
                input_sha256=hashlib.sha256(expected).hexdigest(), fixed_function_video='not_measured')
