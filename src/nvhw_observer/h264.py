"""Four-frame H.264 control with explicit CUVID/NVENC and CPU pixel readback."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

from .codec_top import match_linux_capture
from .falcon_compare import compare, unique_fields
from .functional import bdf_arg
from .inventory import read_identity

FRAMES = 4
FRAME_BYTES = 640 * 480 * 3 // 2
MAX_SAMPLE = 4 * 1024 * 1024
UUID = re.compile(r'GPU-[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}')


def paired_context(bdf):
    identity, _ = read_identity(Path('/sys/bus/pci/devices') / bdf)
    return (Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
            Path('/proc/cmdline').read_text(), identity)


def prepare_pair(bdf, log, profile):
    bdf = bdf_arg(bdf)
    before = paired_context(bdf)
    topology = match_linux_capture(log.read_bytes(), profile, before[1], bdf, before[2])
    return before, topology


def finish_pair(report, before, topology):
    if (report['requested_bdf'] != topology['bdf'] or report['pci_identity'] != before[2]
            or paired_context(topology['bdf']) != before):
        raise ValueError('boot or PCI identity changed during the paired H.264 control')
    report['linux_boot_id'] = before[0]
    report['uefi_top'] = topology
    try:
        report['linux_module_version'] = Path('/sys/module/nvidia/version').read_text().strip()
    except OSError:
        report['linux_module_version'] = None


def invoke(command, cwd, env):
    try:
        child = subprocess.run(command, cwd=cwd, env=env, capture_output=True,
                               timeout=35, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as exc:
        return {'status': 'timeout', 'stderr': (exc.stderr or b'')[-4096:].decode(errors='replace')}, ''
    except OSError as exc:
        return {'status': 'error', 'error': str(exc)}, ''
    return {'status': 'ok' if child.returncode == 0 else 'error', 'exit': child.returncode,
            'stderr': child.stderr[-4096:].decode(errors='replace')}, child.stdout.decode(errors='replace')


def target_uuid(output, bdf):
    fields = [field.strip() for field in output.strip().split(',')]
    if len(fields) == 2 and UUID.fullmatch(fields[1]):
        bus = fields[0].lower()
        if bus == bdf or bus == '0000' + bdf:
            return fields[1]
    raise ValueError('NVIDIA driver did not identify one GPU at the requested BDF')


def gpu_failure(step, codec):
    """Classify an FFmpeg failure and record the boundary its diagnostic identifies."""
    step['failure_point'] = 'unknown'
    if step['status'] == 'timeout':
        return 'timeout'
    error = step.get('stderr', '')
    if 'Unknown decoder' in error or 'Unknown encoder' in error:
        step['failure_point'] = 'ffmpeg_codec_lookup'
        return 'not_measured'
    if 'Cannot load ' in error or 'Could not dynamically load' in error:
        step['failure_point'] = 'library_load'
        return 'error'
    if codec == 'nvenc' and 'Driver does not support the required nvenc API version' in error:
        step['failure_point'] = 'nvenc_api_version'
        versions = re.search(r'Required: (\d+\.\d+) Found: (\d+\.\d+)', error)
        if versions:
            step.update(required_api=versions[1], available_api=versions[2])
        return 'error'
    context = re.search(r'\bcuCtxCreate(?:_v[0-9]+)?\([^\n]*?\)\s+failed\s+->\s+(CUDA_ERROR_\w+)\b', error)
    if context:
        step.update(failure_point='cuda_context_create', cuda_error=context[1])
        return 'error'
    if 'CUDA_ERROR_NO_DEVICE' in error or 'CUDA_ERROR_UNKNOWN' in error:
        return 'error'
    if codec == 'nvenc' and 'OpenEncodeSessionEx failed:' in error:
        step['failure_point'] = 'nvenc_session_open'
        if 'OpenEncodeSessionEx failed: unsupported device (2)' in error:
            step['nvenc_status'] = 2
            return 'unsupported'
        return 'error'
    if codec == 'nvdec' and 'cuvidCreateDecoder' in error:
        step['failure_point'] = 'cuvid_decoder_create'
        return 'unsupported' if 'CUDA_ERROR_NOT_SUPPORTED' in error else 'error'
    if codec == 'nvdec' and 'Codec h264_cuvid is not supported' in error:
        step['failure_point'] = 'cuvid_codec_support'
        return 'unsupported'
    return 'error'


PCIE_FIELDS = {
    'gpu_caps': 3, 'root_caps': 4, 'board_caps': 22,
    'gpu_status': 7, 'root_status': 8, 'board_status': 23,
    'gen_info': 45, 'board_gen_info': 48, 'aslm': 24,
    'width_switch_errors': 25, 'speed_switch_errors': 26,
}


def uint(v):
    return type(v) is int and 0 <= v <= 0xffffffff


def valid_field(value, present):
    return uint(value) if present else value is None


def succeeded(row):
    if (not isinstance(row, dict) or not uint(row.get('os_error')) or 'rm_status' not in row
            or not valid_field(row['rm_status'], row['os_error'] == 0)):
        raise ValueError('invalid RM query status')
    return not row['os_error'] and row['rm_status'] == 0


FALCON_FIELDS = ('eng_desc', 'ctx_attr', 'ctx_buffer_size', 'addr_space_list', 'register_base')
FALCON_STAGES = ('falcons_before', 'falcons_after_decode', 'falcons_after_encode')


def validate_falcons(data, bdf, *, allow_legacy=False):
    """Validate both independent GETs, including partial results."""
    if (not isinstance(data, dict) or data.get('schema') != 'nvhw.falcons.v1'
            or data.get('bdf') != bdf):
        raise ValueError('Falcon helper returned the wrong format or target')
    table = data.get('constructed')
    available = succeeded(table)
    rows = table.get('rows')
    count = table.get('count')
    if (not {'count', 'rows'} <= table.keys() or not valid_field(count, available)
            or (not available and rows is not None)):
        raise ValueError('inconsistent Falcon table status')
    if available:
        if count > 64 or not isinstance(rows, list) or len(rows) != count:
            raise ValueError('invalid Falcon table size')
        for row in rows:
            if (not isinstance(row, dict) or set(row) != set(FALCON_FIELDS)
                    or not all(map(uint, row.values()))):
                raise ValueError('invalid Falcon row')
    source = data.get('pmu_fault_source')
    mapped = succeeded(source)
    if (not uint(source.get('nv2080_type')) or source['nv2080_type'] != 41
            or 'id' not in source or not valid_field(source['id'], mapped)):
        raise ValueError('invalid PMU fault source')
    if allow_legacy and 'architecture' not in data:
        return available
    kinds = {'nvdec0': 19, 'pmu': 41, 'nvenc0': 27, 'sec2': 38}
    architectures = data.get('architecture')
    if not isinstance(architectures, dict) or set(architectures) != set(kinds):
        raise ValueError('incomplete Falcon architecture queries')
    for name, kind in kinds.items():
        row = architectures[name]
        measured = succeeded(row)
        if (not uint(row.get('nv2080_type')) or row['nv2080_type'] != kind
                or 'value' not in row or not valid_field(row['value'], measured)):
            raise ValueError(f'invalid {name} architecture')
    return available


def validate_routes(data, bdf, extended=False):
    """Check the v1 R580 helper record, keeping query failures distinct from zero."""
    if (not isinstance(data, dict) or data.get('schema') != 'nvhw.codec-routes.v1'
            or data.get('bdf') != bdf or not isinstance(data.get('engines'), dict)):
        raise ValueError('route helper returned the wrong format or target')
    listing = data.get('engine_list')
    ok = succeeded(listing)
    ids = listing.get('nv2080_types')
    if 'nv2080_types' not in listing or (not ok and ids is not None):
        raise ValueError('invalid RM list status')
    if ok and (not isinstance(ids, list) or not all(map(uint, ids)) or 1 not in ids):
        raise ValueError('missing RM graphics control or invalid engine list')
    targets = {'gr0': 1, 'ce2': 11, 'nvdec0': 19, 'nvenc0': 27}
    if extended or 'pcie' in data:
        extended = True
        targets['sec2'] = 38
        targets.update((f'nvdec{i}', 19+i) for i in range(8))
        # NV2080_ENGINE_TYPE_NVENC(i) in R580 skips from 29 to 63.
        targets.update((f'nvenc{i}', v) for i, v in enumerate((27, 28, 29, 63)))
        fields = data.get('pcie')
        if not isinstance(fields, dict) or set(fields) != set(PCIE_FIELDS):
            raise ValueError('incomplete PCIe metadata')
        for key, index in PCIE_FIELDS.items():
            field = fields[key]
            got = succeeded(field)
            if (not uint(field.get('index')) or field['index'] != index or 'data' not in field
                    or not valid_field(field['data'], got)):
                raise ValueError(f'invalid PCIe field {key}')
        if set(data['engines']) != set(targets):
            raise ValueError('incomplete extended engine set')
    for name, kind in targets.items():
        row = data['engines'].get(name)
        listed = (kind in ids) if ok else None
        if (not isinstance(row, dict) or not {'listed', 'classes', 'route'} <= row.keys()
                or not uint(row.get('nv2080_type')) or row['nv2080_type'] != kind
                or row['listed'] is not listed):
            raise ValueError(f'inconsistent {name} identity or membership')
        classes = row['classes']
        counted = succeeded(classes)
        if 'count' not in classes or not valid_field(classes['count'], counted):
            raise ValueError(f'invalid {name} class count')
        if extended:
            source = row.get('fault_source')
            mapped = succeeded(source)
            if 'id' not in source or not valid_field(source['id'], mapped):
                raise ValueError(f'invalid {name} MMU source')
        route = row['route']
        if not listed:
            if route is not None:
                raise ValueError(f'unexpected {name} route')
            continue
        queried = succeeded(route)
        if not {'raw_runlist_id', 'runlist_id'} <= route.keys():
            raise ValueError(f'missing {name} route fields')
        raw, number = route['raw_runlist_id'], route['runlist_id']
        if not valid_field(raw, queried):
            raise ValueError(f'invalid {name} raw ID')
        expected = None if raw in (0xffffffff, 0xfffffffb) else raw
        if number != expected or (number is not None and not uint(number)):
            raise ValueError(f'inconsistent {name} runlist')
    return ok


def compare_frames(path, reference, max_error, mean_error):
    if len(reference) != FRAMES * FRAME_BYTES or not path.exists() or path.stat().st_size != len(reference):
        return {'status': 'error', 'error': 'incomplete four-frame readback'}
    pixels = memoryview(path.read_bytes())
    references = [memoryview(reference)[start:start + FRAME_BYTES]
                  for start in range(0, len(reference), FRAME_BYTES)]
    frames = []
    ambiguous = []
    for index, expected in enumerate(references):
        actual = pixels[index * FRAME_BYTES:(index + 1) * FRAME_BYTES]
        errors = [abs(a - b) for a, b in zip(actual, expected)]
        total = sum(errors)
        peak, mean = max(errors), total / FRAME_BYTES
        frames.append({'max_error': peak, 'mean_error': mean,
                       'sha256': hashlib.sha256(actual).hexdigest()})
        # A noisy frame can be within tolerance of two different reference frames.
        # Exact matches are unique because run_h264 checks the reference first.
        if total and peak <= max_error and mean <= mean_error:
            for other_index, other in enumerate(references):
                if other_index != index and sum(abs(a - b) for a, b in zip(actual, other)) <= total:
                    ambiguous.append(index)
                    break
    if ambiguous:
        return {'status': 'error', 'frames': frames, 'ambiguous_frames': ambiguous,
                'error': 'readback does not uniquely match the expected frame order'}
    valid = all(f['max_error'] <= max_error and f['mean_error'] <= mean_error for f in frames)
    return {'status': 'pass' if valid else 'error', 'frames': frames}


def run_h264(bdf, sample, rm_helper=None, *, rm_extended=False, rm_falcons=False):
    if rm_falcons and rm_helper is None:
        raise ValueError('--rm-falcons requires --rm-helper')
    rm_extended = rm_extended or rm_falcons
    if rm_extended and rm_helper is None:
        raise ValueError('--rm-extended requires --rm-helper')
    bdf = bdf_arg(bdf)
    results = {name: {'status': 'not_measured'} for name in ('nvdec', 'nvenc')}
    report = {'schema': 'nvhw.h264.v1', 'requested_bdf': bdf, 'target_verified': False,
              'stages': {}, 'functional_results': results}
    pci_path = Path('/sys/bus/pci/devices') / bdf
    identity, read_errors = read_identity(pci_path)
    report['pci_identity'] = identity
    report['pci_read_errors'] = read_errors
    for key, path in (('linux_boot_id', '/proc/sys/kernel/random/boot_id'),
                      ('linux_module_version', '/sys/module/nvidia/version')):
        try:
            report[key] = Path(path).read_text().strip()
        except OSError:
            report[key] = None
    try:
        version = Path('/proc/driver/nvidia/version').read_text().splitlines()[0]
        if 'NVIDIA UNIX Open Kernel Module' in version:
            report['loaded_module_flavor'] = 'open'
        elif 'NVIDIA UNIX' in version and 'Kernel Module' in version:
            report['loaded_module_flavor'] = 'proprietary'
        else:
            report['loaded_module_flavor'] = 'unknown'
    except (OSError, IndexError):
        report['loaded_module_flavor'] = 'unknown'
    env = dict(os.environ, LC_ALL='C', AV_LOG_FORCE_NOCOLOR='1')
    with tempfile.TemporaryDirectory(prefix='nvhw-video-') as temp:
        work = Path(temp)

        def stage(name, command):
            if rm_falcons:
                start = time.monotonic_ns()
            step, output = invoke(command, work, env)
            if rm_falcons:
                step.update(start_monotonic_ns=start, end_monotonic_ns=time.monotonic_ns())
            report['stages'][name] = step
            return step, output

        # Pin the byte stream used by every decoder to this run.
        try:
            with Path(sample).open('rb') as stream:
                data = stream.read(MAX_SAMPLE + 1)
            if not 0 < len(data) <= MAX_SAMPLE:
                raise ValueError('expected an elementary H.264 sample of at most 4 MiB')
            (work / 'input.h264').write_bytes(data)
        except (ValueError, OSError) as exc:
            report['stages']['sample'] = {'status': 'error', 'error': str(exc)}
            return report
        report['sample_sha256'] = hashlib.sha256(data).hexdigest()
        step, output = stage('stream', ['ffprobe', '-v', 'error', '-f', 'h264', '-select_streams', 'v:0',
                                      '-show_entries', 'stream=width,height,pix_fmt', '-of', 'json', 'input.h264'])
        if step['status'] != 'ok':
            return report
        try:
            streams = json.loads(output)['streams']
            if len(streams) != 1 or (streams[0]['width'], streams[0]['height'],
                                     streams[0]['pix_fmt']) != (640, 480, 'yuv420p'):
                raise ValueError('expected 640x480 8-bit 4:2:0 H.264')
        except (KeyError, TypeError, ValueError) as exc:
            step.update(status='error', error=str(exc))
            return report
        ff = ['ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error', '-xerror']
        decode = ['-f', 'h264', '-i', 'input.h264', '-frames:v', str(FRAMES), '-pix_fmt', 'yuv420p',
                  '-threads:v', '1', '-f', 'rawvideo']
        step, _ = stage('cpu_reference', ff + ['-c:v', 'h264'] + decode + ['reference.yuv'])
        ref = work / 'reference.yuv'
        if step['status'] != 'ok':
            return report
        if not ref.exists() or ref.stat().st_size != FRAMES * FRAME_BYTES:
            step.update(status='error', error='incomplete CPU reference')
            return report
        reference = ref.read_bytes()
        if len({reference[i:i + FRAME_BYTES] for i in range(0, len(reference), FRAME_BYTES)}) != FRAMES:
            step.update(status='error', error='reference must contain four distinct frames')
            return report
        step['sha256'] = hashlib.sha256(reference).hexdigest()
        step['distinct_frames'] = FRAMES
        step['frame_sha256'] = [hashlib.sha256(reference[i:i + FRAME_BYTES]).hexdigest()
                                for i in range(0, len(reference), FRAME_BYTES)]

        step, output = stage('driver_identity', ['nvidia-smi', '-i', bdf, '--query-gpu=pci.bus_id,uuid',
                                                '--format=csv,noheader,nounits'])
        try:
            if step['status'] == 'ok':
                env['CUDA_VISIBLE_DEVICES'] = target_uuid(output, bdf)
        except ValueError as exc:
            step.update(status='error', error=str(exc))
        if step['status'] != 'ok':
            step['stdout'] = UUID.sub('[GPU UUID]', output[-1024:]).strip()
            return report
        report['target_verified'] = True

        if rm_helper is not None:
            command = [str(Path(rm_helper).resolve()), bdf]
            if rm_extended:
                command.append('--extended')
            step, output = stage('rm_routes', command)
            try:
                routes = json.loads(output)
                listed = validate_routes(routes, bdf, extended=rm_extended)
                step['observation'] = routes
                if not listed and step['status'] == 'ok':
                    step.update(status='error', error='RM engine list unavailable')
            except ValueError as exc:
                if step['status'] == 'ok':
                    step.update(status='error', error=str(exc))

        def sample_falcons(name):
            if not rm_falcons:
                return
            sample_step, payload = stage(name, [str(Path(rm_helper).resolve()), bdf, '--falcons'])
            try:
                observation = json.loads(payload, object_pairs_hook=unique_fields)
                available = validate_falcons(observation, bdf)
                if sample_step['status'] == 'timeout' or (available and sample_step['status'] != 'ok'):
                    sample_step['error'] = 'Falcon helper and table status disagree'
                    return
                sample_step['observation'] = observation
                if not available and sample_step['status'] == 'ok':
                    sample_step.update(status='error', error='constructed Falcon list unavailable')
            except (ValueError, RecursionError) as exc:
                if sample_step['status'] == 'ok':
                    sample_step.update(status='error', error=str(exc))

        sample_falcons('falcons_before')
        step, _ = stage('cuvid', ff + ['-c:v', 'h264_cuvid', '-gpu', '0'] + decode + ['decoded.yuv'])
        decoded = work / 'decoded.yuv'
        step['output_bytes'] = decoded.stat().st_size if decoded.exists() else 0
        if step['status'] == 'ok':
            results['nvdec'] = compare_frames(decoded, reference, 1, 1)
            if results['nvdec']['status'] != 'pass':
                step['failure_point'] = 'frame_validation'
        else:
            results['nvdec']['status'] = gpu_failure(step, 'nvdec')

        sample_falcons('falcons_after_decode')
        step, _ = stage('nvenc', ff + ['-f', 'rawvideo', '-pixel_format', 'yuv420p', '-video_size', '640x480',
                                     '-framerate', '4', '-i', 'reference.yuv', '-frames:v', str(FRAMES),
                                     '-c:v', 'h264_nvenc', '-gpu', '0', '-qp', '0', '-f', 'h264', 'encoded.h264'])
        sample_falcons('falcons_after_encode')
        if rm_falcons:
            snapshots = [report['stages'][label] for label in FALCON_STAGES]
            observations = [item.get('observation') for item in snapshots]
            report['falcon_comparison'] = compare(observations)
            report['falcon_rows_equal'] = (report['falcon_comparison']['constructed']['ordered_equal']
                                           if all(item['status'] == 'ok' for item in snapshots) else None)
        encoded = work / 'encoded.h264'
        step['output_bytes'] = encoded.stat().st_size if encoded.exists() else 0
        if step['output_bytes']:
            step['sha256'] = hashlib.sha256(encoded.read_bytes()).hexdigest()
        if step['status'] != 'ok':
            results['nvenc']['status'] = gpu_failure(step, 'nvenc')
            return report
        if not step['output_bytes']:
            step['failure_point'] = 'bitstream_output'
            results['nvenc'] = {'status': 'error', 'error': 'empty H.264 bitstream'}
            return report
        step, _ = stage('nvenc_readback', ff + ['-c:v', 'h264', '-f', 'h264', '-i', 'encoded.h264',
                                               '-pix_fmt', 'yuv420p', '-threads:v', '1',
                                               '-f', 'rawvideo', 'readback.yuv'])
        readback = work / 'readback.yuv'
        step['output_bytes'] = readback.stat().st_size if readback.exists() else 0
        if step['status'] == 'ok':
            results['nvenc'] = compare_frames(readback, reference, 4, 1)
            if results['nvenc']['status'] != 'pass':
                step['failure_point'] = 'frame_validation'
        else:
            step['failure_point'] = 'cpu_bitstream_decode'
            results['nvenc']['status'] = step['status']
        results['nvenc']['bitstream_bytes'] = encoded.stat().st_size
        return report
