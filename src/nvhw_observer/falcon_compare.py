"""Independent comparisons of three R580 helper snapshots. No GPU calls."""
from collections import Counter
import hashlib
import json

from .functional import bdf_arg

ARCH_NAMES = ('nvdec0', 'nvenc0', 'pmu', 'sec2')


def _query(samples, key):
    status = [None if q is None else [q['os_error'], q['rm_status']] for q in samples]
    values = [q[key] if q is not None else None for q in samples]
    return {'status_by_stage': status, 'values_by_stage': values,
            'status_equal': None if None in status else status[0] == status[1] == status[2],
            'values_equal': None if None in values else values[0] == values[1] == values[2]}


def _tables(observations):
    rows = [s['constructed']['rows'] if s else None for s in observations]
    if any(r is None for r in rows):
        return {'ordered_equal': None, 'contents_equal': None, 'changed_descriptors': None}
    # Treat rows as a multiset. A repeated descriptor can have several rows.
    def by_id(table):
        result = {}
        for row in table:
            result.setdefault(row['eng_desc'], Counter())[tuple(sorted(row.items()))] += 1
        return result
    a, b, c = map(by_id, rows)
    changed = sorted(k for k in a.keys() | b.keys() | c.keys() if not a.get(k) == b.get(k) == c.get(k))
    return {'ordered_equal': rows[0] == rows[1] == rows[2],
            'contents_equal': not changed, 'changed_descriptors': changed}


def compare(observations):
    """Use validated samples in before, after decode, after encode order."""
    if len(observations) != 3:
        raise ValueError('expected three Falcon checkpoints')
    return {'constructed': _tables(observations),
            'architecture': {
                name: _query([s.get('architecture', {}).get(name) if s else None for s in observations], 'value')
                for name in ARCH_NAMES},
            'pmu_fault_source': _query([s['pmu_fault_source'] if s else None for s in observations], 'id')}


def unique_fields(fields):
    result = dict(fields)
    if len(result) != len(fields):
        raise ValueError('duplicate report key')
    return result


def analyze(path):
    """Recompute from the five timed stages, ignoring any derived comparison."""
    from .h264 import FALCON_STAGES, validate_falcons

    limit = 2 * 1024 * 1024
    with path.open('rb') as source:
        raw = source.read(limit+1)
    if len(raw) > limit:
        raise ValueError('H.264 report exceeds 2 MiB')
    try:
        data = json.loads(raw, object_pairs_hook=unique_fields)
    except RecursionError as exc:
        raise ValueError('invalid H.264 report') from exc
    if (not isinstance(data, dict) or data.get('schema') != 'nvhw.h264.v1'
            or data.get('target_verified') is not True or not isinstance(data.get('requested_bdf'), str)
            or not isinstance(data.get('stages'), dict)):
        raise ValueError('expected an H.264 report with verified target')
    bdf = bdf_arg(data['requested_bdf'])
    samples = []
    previous = 0
    versions = set()
    for name in (FALCON_STAGES[0], 'cuvid', FALCON_STAGES[1], 'nvenc', FALCON_STAGES[2]):
        step = data['stages'].get(name)
        if not isinstance(step, dict) or step.get('status') not in ('ok', 'error', 'timeout'):
            raise ValueError('missing or malformed stage ' + name)
        start, end = step.get('start_monotonic_ns'), step.get('end_monotonic_ns')
        if type(start) is not int or type(end) is not int or not previous <= start <= end:
            raise ValueError('invalid H.264 stage timing')
        previous = end
        if name not in FALCON_STAGES:
            continue
        record = step.get('observation')
        if record is None:
            if step['status'] == 'ok':
                raise ValueError('missing Falcon observation')
        else:
            available = validate_falcons(record, bdf, allow_legacy=True)
            if step['status'] == 'timeout' or available != (step['status'] == 'ok'):
                raise ValueError('Falcon helper and table status disagree')
            versions.add('architecture' in record)
        samples.append(record)
    if len(versions) > 1:
        raise ValueError('mixed Falcon helper formats')
    return {'schema': 'nvhw.falcon-comparison.v1', 'report_sha256': hashlib.sha256(raw).hexdigest(),
            'requested_bdf': bdf, 'checkpoints': list(FALCON_STAGES), 'falcon_comparison': compare(samples),
            'architecture_collected': next(iter(versions), None), 'codec_execution': 'not_measured'}
