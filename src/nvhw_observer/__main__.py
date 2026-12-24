import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from .inventory import collect
from .codec_top import PROFILES
from .profiles import CATALOG
from .report import envelope, validate
from . import __version__


def sha_arg(value):
    if not re.fullmatch('[0-9a-fA-F]{64}', value):
        raise argparse.ArgumentTypeError('expected a SHA-256 digest')
    return value.lower()


def emit(value, output):
    text = json.dumps(value, indent=2, ensure_ascii=False) + '\n'
    if output:
        # Never overwrite a previous experiment's evidence.
        with output.open('x', encoding='utf-8') as stream:
            stream.write(text)
    else:
        print(text, end='')


def main(argv=None):
    parser = argparse.ArgumentParser(description='NVHW-observer research tools')
    parser.add_argument('--version', action='version', version='%(prog)s '+__version__)
    sub = parser.add_subparsers(dest='command', required=True)
    display = sub.add_parser('inspect-display', help='read Linux DRM primary nodes and configured modes')
    display.add_argument('--output', type=Path)
    inv = sub.add_parser('inventory', help='PCI identity only; no BAR/config/ROM access')
    inv.add_argument('--pci-root', type=Path, default=Path('/sys/bus/pci/devices'))
    inv.add_argument('--output', type=Path)
    profiles = sub.add_parser('profiles', help='planned boards and validation state')
    profiles.add_argument('--output', type=Path)
    gl = sub.add_parser('test-opengl', help='explicit NVIDIA EGLDevice shader/pixel test')
    gl.add_argument('--bdf', required=True, help='full PCI BDF, e.g. 0000:01:00.0')
    gl.add_argument('--timeout', type=float, default=30)
    gl.add_argument('--backend', choices=('egl', 'glx'), default='egl')
    gl.add_argument('--display', help='existing X display for GLX')
    gl.add_argument('--provider', help='NVIDIA PRIME provider, e.g. NVIDIA-G0')
    gl.add_argument('--interop', action='store_true', help='also validate GL/CUDA buffer round trip (GLX)')
    gl.add_argument('--save-frames', type=Path, metavar='DIR',
                    help='save each EGL readback and CPU reference as RGBA8 in a new directory')
    gl.add_argument('--output', type=Path)
    ffv1 = sub.add_parser('test-vulkan-ffv1', help='compare Vulkan compute FFV1 with CPU in both directions')
    ffv1.add_argument('--bdf', required=True)
    ffv1.add_argument('--ffmpeg', default='ffmpeg', help='FFmpeg with FFV1 Vulkan support')
    ffv1.add_argument('--reference-ffmpeg', default='ffmpeg', help='FFmpeg with CPU FFV1 support')
    ffv1.add_argument('--icd', type=Path, default=Path('/usr/share/vulkan/icd.d/nvidia_icd.json'))
    ffv1.add_argument('--output', type=Path)
    h264 = sub.add_parser('test-h264', help='verify four H.264 frames with explicit CUVID and NVENC')
    h264.add_argument('--bdf', required=True, help='full NVIDIA PCI BDF')
    h264.add_argument('--sample', required=True, type=Path, help='640x480 8-bit 4:2:0 elementary H.264')
    h264.add_argument('--output', type=Path)
    h264.add_argument('--uefi-top', type=Path, help='pair with an EFI TOP log using the Linux nvhw_run= boot marker')
    h264.add_argument('--top-profile', choices=tuple(PROFILES))
    h264.add_argument('--rm-helper', type=Path, metavar='EXECUTABLE',
                      help='also collect NVIDIA RM engine, class and runlist evidence with codec_routes')
    h264.add_argument('--rm-extended', action='store_true',
                      help='include PCIe and all R580 video engine types (missing MMU routes can log NVRM messages)')
    h264.add_argument('--rm-falcons', action='store_true',
                      help='include --rm-extended and sample constructed Falcons and PMU around each codec')
    top = sub.add_parser('analyze-codec-top', help='decode a pre-OS codec device-table capture')
    top.add_argument('--profile', required=True, choices=tuple(PROFILES))
    top.add_argument('log', type=Path)
    top.add_argument('--run-id', required=True, help='32 hexadecimal digits from the paired Linux run')
    top.add_argument('--routing', action='store_true',
                     help='include valid TOP fault IDs and interrupt/reset bit indices')
    top.add_argument('--output', type=Path)
    falcons = sub.add_parser('analyze-falcons', help='compare three checkpoints in a saved test-h264 report')
    falcons.add_argument('report', type=Path)
    falcons.add_argument('--output', type=Path)
    imports = sub.add_parser('analyze-gsp-import', help='check HWTGSP1 R580 import logs offline')
    imports.add_argument('log', type=Path)
    imports.add_argument('--output', type=Path)
    log = sub.add_parser('analyze-v6', help='offline archived TU102 v6 log analysis')
    log.add_argument('log', type=Path)
    log.add_argument('--efi-sha256', required=True, type=sha_arg)
    log.add_argument('--source-sha256', required=True, type=sha_arg)
    log.add_argument('--output', type=Path)
    passive = sub.add_parser('analyze-m1', help='offline NVHW passive M1 log analysis')
    passive.add_argument('log', type=Path)
    passive.add_argument('--manifest', required=True, type=Path)
    passive.add_argument('--output', type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == 'analyze-falcons':
            from .falcon_compare import analyze
            emit(analyze(args.report), args.output)
            return 0
        if args.command == 'analyze-gsp-import':
            from .gsp_import import analyze
            emit(analyze(args.log), args.output)
            return 0
        if args.command == 'analyze-codec-top':
            from .codec_top import parse
            value = parse(args.log.read_bytes(), args.run_id, args.profile, routing=args.routing)
            emit(value, args.output)
            return 2 if value.get('status') == 'unavailable' else 0
        if args.command == 'test-vulkan-ffv1':
            from .vulkan_ffv1 import run
            result = run(args.bdf, args.ffmpeg, args.reference_ffmpeg, args.icd)
            emit(result, args.output)
            return 0 if all(r['status'] == 'pass' for r in result['ffv1'].values()) else 2
        if args.command in ('test-opengl', 'test-h264'):
            from .functional import run_opengl
            pair = None
            if args.command == 'test-h264':
                from .h264 import finish_pair, prepare_pair, run_h264
                if args.rm_falcons and args.rm_helper is None:
                    raise ValueError('--rm-falcons requires --rm-helper')
                if args.rm_extended and args.rm_helper is None:
                    raise ValueError('--rm-extended requires --rm-helper')
                if bool(args.uefi_top) != bool(args.top_profile):
                    raise ValueError('--uefi-top and --top-profile must be provided together')
                if args.uefi_top:
                    pair = prepare_pair(args.bdf, args.uefi_top, args.top_profile)
            elif args.save_frames is not None:
                if args.backend != 'egl':
                    raise ValueError('--save-frames requires the EGL backend')
                if args.save_frames.exists() or args.save_frames.is_symlink() or args.save_frames == args.output:
                    raise ValueError('--save-frames needs a new directory distinct from --output')
            # Reserve the output before any GPU work; refuse existing evidence.
            stream = args.output.open('x', encoding='utf-8') if args.output else None
            try:
                if args.command == 'test-h264':
                    value = run_h264(args.bdf, args.sample, args.rm_helper,
                                     rm_extended=args.rm_extended, rm_falcons=args.rm_falcons)
                    if pair:
                        try:
                            finish_pair(value, *pair)
                        except (OSError, ValueError) as exc:
                            value = {'schema': 'nvhw.h264.pair-error.v1', 'requested_bdf': args.bdf,
                                     'error': str(exc)}
                    passed = 'functional_results' in value and all(
                        r['status'] == 'pass' for r in value['functional_results'].values())
                    if pair and value.get('uefi_top', {}).get('status') == 'unavailable':
                        passed = False
                    if args.rm_helper:
                        passed = passed and value['stages'].get('rm_routes', {}).get('status') == 'ok'
                    if args.rm_falcons:
                        passed = passed and value.get('falcon_rows_equal') is not None
                else:
                    value = run_opengl(args.bdf, args.timeout, args.backend, args.display,
                                       args.provider, args.interop, save_frames=args.save_frames)
                    passed = value['functional_results']['opengl']['status'] == 'pass'
                    if args.interop:
                        passed = passed and value.get('gl_cuda_interop', {}).get('status') == 'pass'
                if stream:
                    json.dump(value, stream, indent=2, ensure_ascii=False)
                    stream.write('\n')
                else:
                    emit(value, None)
                return 0 if passed else 2
            finally:
                if stream:
                    stream.close()
        elif args.command == 'profiles':
            value = {'schema': 'hwt.profile-catalog.v1', 'profiles': CATALOG}
            code = 0
        elif args.command == 'inspect-display':
            from .display import collect as collect_display
            value = collect_display()
            code = 2 if value['errors'] else 0
        elif args.command == 'inventory':
            value = collect(args.pci_root)
            validate(value)
            code = 0 if not value['enumeration_errors'] and all(
                not d['identity_errors'] and not d['driver_error'] for d in value['devices']) else 2
        elif args.command == 'analyze-m1':
            from .passive_m1 import analyze
            raw = args.log.read_bytes()
            manifest_bytes = args.manifest.read_bytes()
            value = envelope('uefi_passive_m1')
            value['input'] = {'log_sha256': hashlib.sha256(raw).hexdigest(),
                              'manifest_sha256': hashlib.sha256(manifest_bytes).hexdigest()}
            value['analysis'] = analyze(raw.decode('utf-8'), json.loads(manifest_bytes))
            validate(value)
            result = value['analysis']
            code = 0 if not result['errors'] and result['capture_complete'] and result['diagnostics_complete'] else 2
        else:
            from .legacy_v6.authority import analyze
            raw = args.log.read_bytes()
            value = envelope('uefi_v6_log')
            value['input'] = {'log_sha256': hashlib.sha256(raw).hexdigest(),
                              'expected_efi_sha256': args.efi_sha256,
                              'expected_source_sha256': args.source_sha256}
            value['analysis'] = analyze(raw.decode('utf-8'), args.efi_sha256, args.source_sha256)
            validate(value)
            result = value['analysis']
            # Cancellation/no-target is a valid negative control but not a complete capture.
            code = 0 if not result['errors'] and result['protocol_complete'] and result['diagnostics_complete'] else 2
        emit(value, args.output)
        return code
    except (OSError, UnicodeError, ValueError) as exc:
        print(f'nvhw-observer: {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
