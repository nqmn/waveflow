"""DeepSense adapter contracts and analytical unit checks, NOT dataset evidence."""
from copy import deepcopy
import csv
import importlib.util
from pathlib import Path
import json
import math

import numpy as np
import pytest
from scipy.io import savemat

from app.studio_deepsense import SCHEMA, run_deepsense, _power_score
from app.validators import ValidationError

# The CLI script is intentionally not installed as an app package.
_converter_spec = importlib.util.spec_from_file_location(
    "deepsense_local_converter", Path(__file__).resolve().parents[1] / "tools" / "deepsense_to_waveflow.py")
_converter = importlib.util.module_from_spec(_converter_spec)
_converter_spec.loader.exec_module(_converter)
convert = _converter.convert


def analytical_dataset():
    """Invented tiny sequence fixture for arithmetic and isolation tests only."""
    def row(sid, group, split, distance, oracle, second=None):
        powers = [0.] * 64
        powers[oracle] = 4.
        if second is not None:
            powers[second] = 1.
        return {'sample_id': sid, 'group_id': group, 'split': split,
                'lidar': [distance] + [0.] * 215, 'power': powers}
    return {'schema': SCHEMA, 'source_kind': 'analytical-fixture', 'scenario': 8,
            'lidar_format': 'scr216', 'power_unit': 'linear',
            'provenance': {'source_url': 'analytical://unit-test-only'},
            'samples': [row('a', 'g1', 'train', 1, 11), row('b', 'g2', 'train', 10, 22),
                        row('c', 'g3', 'validation', 1.1, 11), row('d', 'g4', 'validation', 9.9, 22),
                        row('e', 'g5', 'test', 1.2, 11), row('f', 'g6', 'test', 9.8, 33, 22)]}


def test_no_data_never_claims_measurement():
    result = run_deepsense({})
    assert result['result']['dataset_status'] == 'missing'
    assert result['result']['dataset_ready'] is False
    assert result['result']['evaluated'] is False
    assert result['result']['real_data_verified'] is False
    assert result['result']['published_top1_pct'] == 58.4
    assert result['result']['published_top5_pct'] == 94.9
    assert 'top1_pct' not in result['result']
    assert not result['rows']


def test_analytical_fixture_independent_arithmetic():
    dataset = analytical_dataset()
    runs = run_deepsense({'dataset': dataset})
    r = runs['result']
    assert r['dataset_status'] == 'analytical-fixture'
    assert r['dataset_ready'] is False
    assert r['evaluated'] and not r['real_data_verified']
    assert r['train_count'] == r['validation_count'] == r['test_count'] == 2
    assert r['train_group_count'] == r['validation_group_count'] == r['test_group_count'] == 2
    assert r['group_overlap_count'] == 0
    assert r['oracle_labels_valid'] and r['top5_at_least_top1'] and r['normalized_powers_valid']
    assert r['selected_k'] == 1
    assert r['validation_top1_pct'] == 100
    assert r['top1_pct'] == 50
    assert r['top5_pct'] == 50
    assert [row['predicted_beam'] for row in runs['rows']] == [11, 22]
    assert [row['oracle_beam'] for row in runs['rows']] == [11, 33]
    assert r['mean_normalized_power'] == pytest.approx((1 + .25) / 2)
    assert r['mean_regret_db'] == pytest.approx(10 * math.log10(4) / 2)
    assert r['baseline_mean_normalized_power'] == pytest.approx(.5)
    assert r['baseline_zero_selected_power_count'] == 1
    assert r['top5_probe_mean_normalized_power'] == pytest.approx(.625)
    assert r['top5_probe_overhead_reduction_pct'] == pytest.approx(100 * 59 / 64)
    assert json.dumps(runs, allow_nan=False) == json.dumps(run_deepsense({'dataset': dataset}), allow_nan=False)


def test_test_powers_and_user_fake_labels_do_not_change_fit_or_predictions():
    original = analytical_dataset()
    first = run_deepsense({'dataset': original})
    updated = deepcopy(original)
    for row in updated['samples']:
        if row['split'] == 'test':
            row['power'] = [1.] * 64
            row['power'][1] = 5.
            row['beam_index'] = 22  # arbitrary supplied labels never enter inference
            row['features'] = [99., 100.]
    second = run_deepsense({'dataset': updated})
    assert first['artifacts']['model'] == second['artifacts']['model']
    assert [r['predicted_top5'] for r in first['rows']] == [r['predicted_top5'] for r in second['rows']]
    assert [r['oracle_beam'] for r in second['rows']] == [1, 1]
    assert first['result']['dataset_sha256'] != second['result']['dataset_sha256']


@pytest.mark.parametrize('edit,match', [
    (lambda d: d['samples'][4].update(group_id='g1'), 'overlaps splits'),
    (lambda d: d['samples'][4].update(sample_id='a'), 'duplicate sample_id'),
    (lambda d: d['samples'][4].update(lidar=d['samples'][0]['lidar']), 'identical nonempty'),
    (lambda d: d['samples'][4].update(power=[0.] * 64), 'oracle must be positive'),
    (lambda d: d['samples'][4].update(lidar=[1., 2.]), 'shape'),
    (lambda d: d['samples'][4].update(power=[float('nan')] * 64), 'finite JSON'),
    (lambda d: d['samples'][4].update(lidar='../../file.npy'), 'numeric JSON array'),
    (lambda d: d.update(schema='other'), 'schema'),
    (lambda d: d.update(samples=[r for r in d['samples'] if r['split'] != 'test']), 'all train'),
])
def test_invalid_inputs_rejected(edit, match):
    data = analytical_dataset()
    edit(data)
    with pytest.raises(ValidationError, match=match):
        run_deepsense({'dataset': data})


def test_db_and_zero_power_math():
    assert _power_score(np.array([-80., -70.]), 0, 1, 'dB') == pytest.approx((.1, 10))
    assert _power_score(np.array([0., 1.]), 0, 1, 'linear') == (0, None)
    assert _power_score(np.array([4., 1.]), 1, 0, 'linear') == pytest.approx((.25, 10 * math.log10(4)))


def test_angle_range_format_and_unverified_origin():
    data = analytical_dataset()
    data['source_kind'] = 'deepsense6g'  # tests status contract only, NOT authentic data
    data['provenance']['source_url'] = 'https://example.invalid/fixture'
    data['lidar_format'] = 'angle-range'
    data['angles_rad'] = np.linspace(-math.pi, math.pi, 416).tolist()
    for row in data['samples']:
        row['lidar'] += [0.] * 200
    run = run_deepsense({'dataset': data})
    assert run['result']['dataset_ready']
    assert run['result']['dataset_status'] == 'imported-unverified'
    assert not run['result']['real_data_verified']
    assert run['result']['mean_normalized_power'] == pytest.approx(.625)
    assert len(run['point_cloud']) == 1
    data['samples'][0]['lidar'] = np.column_stack((data['angles_rad'], data['samples'][0]['lidar'])).tolist()
    assert run_deepsense({'dataset': data})['result']['top1_pct'] == 50


def test_local_converter_group_partition_and_file_formats(tmp_path):
    """Invented local .mat/.txt source-shaped files, not actual DeepSense rows."""
    fields = ['index', 'seq_index', 'unit1_lidar_SCR', 'unit1_pwr_60ghz']
    metadata = []
    for i in range(5):
        for j in range(2):
            n = 2 * i + j
            name = f'lidar{n}.mat'
            pwr = f'power{n}.txt'
            scan = np.zeros((216, 2)); scan[0, 0] = n + 1
            savemat(tmp_path / name, {'data': scan})
            power = np.ones(64); power[n] = 9.
            np.savetxt(tmp_path / pwr, power)
            metadata.append({'index': str(n), 'seq_index': f'g{i}', 'unit1_lidar_SCR': './' + name,
                             'unit1_pwr_60ghz': '/' + pwr})
    def write_csv():
        with (tmp_path / 'scenario8.csv').open('w', newline='') as fp:
            writer = csv.DictWriter(fp, fieldnames=fields)
            writer.writeheader(); writer.writerows(metadata)
    write_csv()
    attachment = convert(tmp_path, power_unit='linear', max_samples=10, max_per_group=2)
    parts = {s: {r['group_id'] for r in attachment['samples'] if r['split'] == s}
             for s in ('train', 'validation', 'test')}
    assert parts == {'train': {'g0', 'g1', 'g2'}, 'validation': {'g3'}, 'test': {'g4'}}
    assert len(attachment['samples']) == 10
    assert len(attachment['provenance']['sample_files_sha256']) == 64
    assert run_deepsense({'dataset': attachment})['result']['evaluated']
    metadata[0]['unit1_lidar_SCR'] = '../outside.mat'; write_csv()
    with pytest.raises(ValueError, match='Unsafe source path'):
        convert(tmp_path, power_unit='linear', max_samples=10, max_per_group=2)


def test_temporal_converter_preserves_consecutive_source_rows(tmp_path):
    # Generated source-shaped fixture; no real measurements acquired.
    fields = ['index', 'seq_index', 'unit1_lidar_SCR', 'unit1_pwr_60ghz']
    with (tmp_path / 'scenario8.csv').open('w', newline='') as fp:
        writer = csv.DictWriter(fp, fieldnames=fields)
        writer.writeheader()
        for group in range(5):
            for i in range(17):
                n = group*17+i
                scan = np.zeros((216,2)); scan[0,0] = n+1
                savemat(tmp_path / f'{n}.mat', {'data':scan})
                powers = np.ones(64); powers[n%64] = 5
                np.savetxt(tmp_path / f'{n}.txt', powers)
                writer.writerow(dict(index=n,seq_index=group,unit1_lidar_SCR=f'{n}.mat',unit1_pwr_60ghz=f'{n}.txt'))
    data = convert(tmp_path,power_unit='linear',max_samples=75,max_per_group=15,temporal=True)
    groups = {r['group_id'] for r in data['samples']}
    for group in groups:
        rows = [r for r in data['samples'] if r['group_id']==group]
        assert len(rows)>=11
        assert [r['frame_index'] for r in rows] == list(range(len(rows)))
        assert np.all(np.diff([int(r['sample_id']) for r in rows])==1)
    assert {r['split'] for r in data['samples']} == {'train','validation','test'}
