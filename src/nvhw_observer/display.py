"""Inventory the Linux KMS resources visible to this process on each primary node.

Only uses public libdrm getters. Neither reads framebuffer data nor sets a mode.
The monitor service can also install this file as an independent diagnostic.
"""
import ctypes as c
from datetime import datetime, timezone
import errno
import os
from pathlib import Path
import platform
import re
import stat


class Resources(c.Structure):
    # xf86drmMode.h, drmModeRes. The size limits are separate from configured modes.
    _fields_ = [field for name in ('fbs', 'crtcs', 'connectors', 'encoders')
                for field in [('count_' + name, c.c_int), (name, c.POINTER(c.c_uint32))]]
    _fields_ += [(name, c.c_uint32) for name in ('min_width', 'max_width', 'min_height', 'max_height')]


class Crtc(c.Structure):
    # Prefix of drmModeCrtc. Libdrm owns the allocation including the suffix.
    _fields_ = [(name, c.c_uint32) for name in
                ('crtc_id', 'buffer_id', 'x', 'y', 'width', 'height')] + [('mode_valid', c.c_int)]


def library():
    lib = c.CDLL('libdrm.so.2', use_errno=True)
    for name, record, args in [('Resources', Resources, [c.c_int]),
                               ('Crtc', Crtc, [c.c_int, c.c_uint32])]:
        get = getattr(lib, 'drmModeGet' + name)
        get.restype, get.argtypes = c.POINTER(record), args
        free = getattr(lib, 'drmModeFree' + name)
        free.restype, free.argtypes = None, [c.POINTER(record)]
    return lib


def checked(call, *args):
    c.set_errno(0)
    pointer = call(*args)
    if not pointer:
        number = c.get_errno() or errno.EIO
        raise OSError(number, os.strerror(number))
    return pointer


def ids(row, key):
    count = getattr(row, 'count_' + key)
    pointer = getattr(row, key)
    if not 0 <= count <= 65536 or (count and not pointer):
        raise ValueError('invalid DRM count or array for ' + key)
    values = list(pointer[:count]) if count else []
    if 0 in values or len(set(values)) != count:
        raise ValueError('invalid DRM object IDs for ' + key)
    return values


def resources(lib, fd):
    pointer = checked(lib.drmModeGetResources, fd)
    try:
        result = {name: ids(pointer.contents, name) for name in ('crtcs', 'encoders', 'connectors')}
        bounds = {key: getattr(pointer.contents, key)
                  for key in ('min_width', 'max_width', 'min_height', 'max_height')}
    finally:
        lib.drmModeFreeResources(pointer)
    return result, bounds


def read_kms(lib, fd):
    first, bounds = resources(lib, fd)
    modes = []
    for key in first['crtcs']:
        pointer = checked(lib.drmModeGetCrtc, fd, key)
        try:
            crtc = pointer.contents
            if crtc.crtc_id != key or crtc.mode_valid not in (0, 1):
                raise ValueError('inconsistent CRTC response')
            size = [crtc.width, crtc.height] if crtc.mode_valid else None
            modes.append(dict(id=key, mode_valid=bool(crtc.mode_valid), size=size))
        finally:
            lib.drmModeFreeCrtc(pointer)
    if resources(lib, fd) != (first, bounds):
        raise ValueError('KMS resources changed during sampling')
    return dict(counts={k: len(v) for k, v in first.items()}, ids=first, modes=modes, size_limits=bounds)


def identity(node):
    owner = (node/'device').resolve(strict=True)
    major, minor = (int(v) for v in (node/'dev').read_text().split(':'))
    driver = owner/'driver'
    return dict(owner=owner.name, dev=[major, minor],
                driver=driver.resolve(strict=True).name if driver.is_symlink() else None)


def inspect_node(node, dev_root, lib):
    row = dict(drm=node.name, kms=None, error=None)
    phase = 'identity'
    try:
        initial = identity(node)
        row.update(initial)
        phase = 'open'
        fd = os.open(dev_root/node.name, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW)
        try:
            phase = 'node'
            info = os.fstat(fd)
            if not stat.S_ISCHR(info.st_mode) or info.st_rdev != os.makedev(*initial['dev']):
                raise ValueError('DRM node differs from sysfs')
            phase = 'resources'
            result = read_kms(lib, fd)
            phase = 'recheck'
            if identity(node) != initial:
                raise ValueError('DRM owner changed during sampling')
            row['kms'] = result
        finally:
            os.close(fd)
    except (OSError, ValueError) as error:
        row['error'] = dict(phase=phase, errno=getattr(error, 'errno', None), reason=str(error))
    return row


def collect(drm=Path('/sys/class/drm'), dev_root=Path('/dev/dri')):
    report = dict(schema='nvhw.display.v1', kernel=platform.release(),
                  created_utc=datetime.now(timezone.utc).isoformat(), devices=[], errors=[])
    try:
        lib = library()
        cards = [d for d in sorted(drm.iterdir()) if re.fullmatch(r'card[0-9]+', d.name)]
        if not cards:
            report['errors'].append('no primary DRM node found')
        for node in cards:
            row = inspect_node(node, dev_root, lib)
            if row['error']:
                report['errors'].append(node.name)
            report['devices'].append(row)
    except (OSError, AttributeError) as error:
        report['errors'].append(str(error))
    return report


if __name__ == '__main__':
    import json
    snapshot = collect()
    print(json.dumps(snapshot, indent=2))
    raise SystemExit(2 if snapshot['errors'] else 0)
