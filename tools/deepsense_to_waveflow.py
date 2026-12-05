#!/usr/bin/env python3
"""Extract a bounded, group-disjoint WaveFlow attachment from local Scenario 8.

No network requests; originals are neither changed nor bundled. Obtain the
licensed dataset separately. The source sequence partition follows the paper's
ordered first-80%/last-20% sequence split; we reserve some training sequences
for calibration, and sample a bounded number of frames per group. This is not
a reproduction of the authors' temporal model or its exact train/test windows.
"""
import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import sys

import numpy as np
from scipy.io import loadmat

# Allow `python tools/deepsense_to_waveflow.py ...` from the checkout.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.studio_deepsense import (BEAMS, MAX_JSON_BYTES, MAX_SAMPLES, SCHEMA, SOURCE_URL,
                                  _read_dataset)
from app.validators import ValidationError


def _under_root(root, value):
    # Original Scenario 8 paths are './unit1/...' or '/unit1/...'. Treat
    # these as dataset-relative, not OS-root absolute paths. Reject traversal
    # and symlink escapes; this converter never consults URLs or pickle data.
    value = str(value).replace('\\', '/')
    rel = PurePosixPath(value.lstrip('/'))
    if not value or '..' in rel.parts or ':' in value:
        raise ValueError(f"Unsafe source path: {value!r}")
    path = (root / rel).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError(f"Missing or out-of-directory source file: {value!r}")
    if path.stat().st_size > 16_000_000:
        raise ValueError(f"Unexpectedly large single source file: {value!r}")
    return path


def _lidar(path, fmt):
    if path.suffix.lower() == '.npy':
        value = np.load(path, allow_pickle=False)
    elif path.suffix.lower() == '.mat':
        value = loadmat(path, variable_names=['data'])['data']
    elif path.suffix.lower() in ('.txt', '.csv'):
        value = np.loadtxt(path, delimiter=',' if path.suffix.lower() == '.csv' else None)
    else:
        raise ValueError(f"Unexpected LiDAR format: {path.suffix}")
    a = np.asarray(value, dtype=float)
    if fmt == 'scr216' and a.ndim == 2 and a.shape[0] == 216:
        a = a[:, 0]  # Source tutorial + author data feed: SCR ranges in col 0.
    expected = (216,) if fmt == 'scr216' else (416, 2)
    if a.shape != expected or not np.all(np.isfinite(a)):
        raise ValueError(f"{path.name}: expected {fmt} shape {expected}, got {a.shape}")
    return a.tolist()


def _power(path):
    if path.suffix.lower() == '.npy':
        a = np.load(path, allow_pickle=False)
    elif path.suffix.lower() in ('.txt', '.csv'):
        a = np.loadtxt(path, delimiter=',' if path.suffix.lower() == '.csv' else None)
    else:
        raise ValueError(f"Unexpected power format: {path.suffix}")
    a = np.asarray(a, dtype=float).ravel()
    if a.shape != (BEAMS,) or not np.all(np.isfinite(a)):
        raise ValueError(f"{path.name}: expected 64 finite beam powers")
    return a.tolist()


def _even(rows, count):
    """Deterministic evenly spaced slice (rather than only early frames)."""
    if len(rows) <= count:
        return rows
    idx = np.linspace(0, len(rows) - 1, count, dtype=int)
    return [rows[i] for i in idx]


def _pick_field(row, candidates, field):
    for name in candidates:
        if row.get(name):
            return row[name]
    raise ValueError(f"Missing {field} column; expected one of {candidates}")


def convert(scenario_dir, *, csv_name='scenario8.csv', power_unit, lidar_format='scr216',
            max_samples=300, max_per_group=5, temporal=False):
    """Read local CSV, sequence IDs, original measured arrays; return JSON dict."""
    if power_unit not in ('linear', 'dB') or lidar_format not in ('scr216', 'angle-range'):
        raise ValueError('Invalid power unit or LiDAR format')
    if not 3 <= max_samples <= MAX_SAMPLES or not 1 <= max_per_group <= MAX_SAMPLES:
        raise ValueError(f'Bounds: max_samples=3..{MAX_SAMPLES}, max_per_group=1..{MAX_SAMPLES}')
    root = Path(scenario_dir).resolve()
    csv_path = _under_root(root, csv_name)
    grouped = {}
    groups_split = {}
    explicit = None
    sample_ids = set()
    with csv_path.open(encoding='utf-8-sig', newline='') as fp:
        reader = csv.DictReader(fp)
        if not reader.fieldnames or 'seq_index' not in reader.fieldnames or 'index' not in reader.fieldnames:
            raise ValueError('CSV must include original `index` and `seq_index` capture-group columns. '
                             'For challenge split CSVs, join true capture-sequence IDs first; do not infer groups from frames.')
        explicit = 'split' in reader.fieldnames
        for row in reader:
            gid, sid = row['seq_index'].strip(), row['index'].strip()
            if not gid or not sid or sid in sample_ids:
                raise ValueError('CSV contains missing sequence/sample ID or duplicate sample ID')
            sample_ids.add(sid)
            grouped.setdefault(gid, []).append(row)
            if explicit:
                split = row['split'].strip()
                split = 'validation' if split in ('val', 'calibration') else split
                if split not in ('train', 'validation', 'test') or groups_split.setdefault(gid, split) != split:
                    raise ValueError(f'Invalid or overlapping split for group {gid}')
    group_order = list(grouped)  # original CSV encounter order, never frame randomization
    if len(group_order) < 3:
        raise ValueError('At least three capture groups are needed for distinct train/validation/test')
    if not explicit:
        n_training = int(0.8 * len(group_order))
        n_training = max(2, min(len(group_order) - 1, n_training))
        n_calibration = max(1, int(0.2 * n_training))
        for i, gid in enumerate(group_order):
            groups_split[gid] = ('train' if i < n_training - n_calibration else
                                 'validation' if i < n_training else 'test')
    by_split = {s: [g for g in group_order if groups_split[g] == s] for s in ('train', 'validation', 'test')}
    if not all(by_split.values()):
        raise ValueError('All three splits must contain at least one independent capture sequence')
    # Bound total rows while retaining representative coverage of group-based
    # partitions. If the budget is smaller than available groups, subsample
    # groups evenly first. Reserve ~20% each for val and test; at least one.
    reserve = max(1, max_samples // 5)
    budget = {'train': max_samples - 2 * reserve, 'validation': reserve, 'test': reserve}
    if temporal and max_per_group < 11:
        raise ValueError("Temporal export requires --max-per-group at least 11")
    selected = []
    for split, gids in by_split.items():
        eligible = [g for g in gids if len(grouped[g]) >= 11] if temporal else gids
        capacity = max(1, budget[split] // max_per_group) if temporal and budget[split] >= 11 else (0 if temporal else budget[split])
        if not eligible or capacity < 1:
            raise ValueError(f"Insufficient consecutive source rows or budget in {split}")
        chosen_groups = _even(eligible, min(len(eligible), capacity))
        limit = min(max_per_group, max(1, budget[split] // len(chosen_groups)))
        for gid in chosen_groups:
            rows = grouped[gid][:limit] if temporal else _even(grouped[gid], limit)
            for index, row in enumerate(rows):
                selected.append((split, gid, row, index if temporal else None))
    out = []
    files_digest = sha256()
    for split, gid, row, frame_index in selected:
        lidar_columns = ('unit1_lidar_SCR', 'unit1_lidar_SCR_1') if lidar_format == 'scr216' else ('unit1_lidar', 'unit1_lidar_1')
        lidar_path = _under_root(root, _pick_field(row, lidar_columns, 'LiDAR'))
        power_path = _under_root(root, _pick_field(row, ('unit1_pwr_60ghz', 'unit1_pwr_1'), 'power'))
        for p in (lidar_path, power_path):
            files_digest.update(p.relative_to(root).as_posix().encode() + b'\0')
            files_digest.update(sha256(p.read_bytes()).digest())
        out.append({'sample_id': row['index'].strip(), 'group_id': gid, 'split': split,
                    'lidar': _lidar(lidar_path, lidar_format), 'power': _power(power_path),
                    **({'frame_index': frame_index} if frame_index is not None else {})})
    data = {'schema': SCHEMA, 'source_kind': 'deepsense6g', 'scenario': 8,
            'lidar_format': lidar_format, 'power_unit': power_unit,
            'provenance': {'source_url': SOURCE_URL, 'source_sha256': sha256(csv_path.read_bytes()).hexdigest(),
                           'source_sha256_scope': 'source metadata CSV bytes, not the full archive',
                           'sample_files_sha256': files_digest.hexdigest(),
                           'sample_files_sha256_scope': 'digest of selected relative file names and their SHA256 digests in selection order',
                           'split_policy': 'explicit split column and original seq_index' if explicit else
                             'ordered sequence groups: first 80% dev, last 20% test; hold out final 20% of dev groups for calibration',
                           'sampling_policy': f'{"consecutive CSV-order prefix" if temporal else "even sequence/frame slice"}, max {max_samples} samples, max {max_per_group}/group'},
            'samples': out}
    _read_dataset(data)  # same validation as the server; no claim if invalid.
    return data


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('scenario_dir', help='Extracted Scenario 8 development directory containing scenario8.csv and unit1/')
    parser.add_argument('output', help='Output JSON attachment file (must not exist)')
    parser.add_argument('--csv', default='scenario8.csv', help='Metadata CSV path relative to scenario_dir')
    parser.add_argument('--power-unit', required=True, choices=('linear', 'dB'), help='Confirm from source metadata; dB includes dBm')
    parser.add_argument('--lidar-format', choices=('scr216', 'angle-range'), default='scr216')
    parser.add_argument('--max-samples', type=int, default=300)
    parser.add_argument('--temporal', action='store_true', help='Keep consecutive CSV-order frames for template 15 (requires chronological, gap-free source sequence metadata)')
    parser.add_argument('--max-per-group', type=int, default=5)
    a = parser.parse_args(argv)
    try:
        data = convert(a.scenario_dir, csv_name=a.csv, power_unit=a.power_unit, lidar_format=a.lidar_format,
                       max_samples=a.max_samples, max_per_group=a.max_per_group, temporal=a.temporal)
        content = json.dumps(data, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
        if len(content.encode()) > MAX_JSON_BYTES:
            raise ValueError('JSON exceeds import budget; reduce --max-samples')
        with open(a.output, 'x', encoding='utf-8') as fp:
            fp.write(content + '\n')
    except (OSError, ValueError, KeyError, ValidationError) as exc:
        parser.exit(2, f'Conversion failed: {exc}\n')
    print(f"Saved {len(data['samples'])} rows to {a.output}. Import locally in Studio; origin is user-declared, not independently authenticated.")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
