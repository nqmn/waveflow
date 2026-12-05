# Studio / CLI parity and SDR validation gate

## Reproduce the software check

From a checkout of this branch:

```sh
python -m pip install -e '.[web,terminal]'
PYTHONPATH=. python tools/studio_cli_parity.py --out /tmp/waveflow-parity
```

The script writes a Studio project (open `lightris.waveflow.json` in Studio and
run **Connect**), a native CLI topology, the CLI transcript and saved result,
the Studio API result, and a machine-readable summary. It runs the real
`waveflow ui shell` in a subprocess and compares its saved, unrounded output
against the Studio HTTP route. No per-interface corrections are applied.

Fixture: 5.8 GHz, 20 MHz, indoor scenario 1, seed 42, LightRIS with no
fallback, one 8×8 2-bit panel, 40° absolute beam, no feedback or waveform.
Position and gain/noise settings are shared. The absolute threshold was set
to `1e-8` in each metric's own unit before comparing. On base commit
`b0782b11bbf811d475c92265b4631b2f56b242b8`:

| Metric | Studio | CLI | Absolute difference |
| --- | ---: | ---: | ---: |
| SNR (dB) | 28.640903452 | 28.640903452 | 0 |
| Received power (dBm) | −60.246609632 | −60.246609632 | 0 |
| Beam angle (degrees) | 40.000000000 | 40.000000000 | 0 |

**Scope:** this checks one link-budget scenario, not measured BER, SimRIS
parity, arbitrary graphs, or deployment certification. On this base commit,
`connect ... --seed 42` without an explicit beam is captured as beam angle
42 with a null seed by the CLI parser. The fixture passes both arguments
and checks the recorded seed. Do not infer auto-beam seeded parity.

## Compare against independent RF measurements

[Johari et al. (2025)](https://ieeexplore.ieee.org/abstract/document/11214371)
report a 7.42 dB SNR gain and EVM from 57.30% to 24.39%. These are useful as
published context, not holdout data for this fixture. The repo's
[Johari template](../app/reference_templates/09-johari-2025.json) uses
reported EVM/RSSI as inputs, with illustrative geometry and two BER
convention discrepancies. [Example 8](../examples/json/example_8_sdr_validation.json)
includes saved link-loss adjustments. Neither is a raw independent SDR capture
for the fixture above.

For a new bench trial, freeze the topology, radio settings (including
modulation and BER measurement point), calibrated RX reference plane,
panel states, model and comparison rules before opening holdout data.
Use separate calibration captures. Then take paired OFF/ON readings in
at least three held-out sessions, with raw logs and fixed gains. Record
measured RSSI/SNR per pair, bit errors and total compared bits, and the
predicted values for the exact scenario. Compare RSSI as power only after
calibration to the same dBm reference, never as an uncalibrated device index.

Proposed pilot gates, subject to approval *before* collecting holdout data:
absolute RSSI and SNR error ≤3 dB in both OFF and ON for each session median.
Use measured QPSK BER (not EVM-derived BER) and compare against a matching
waveform model at the same demodulation/coding point. For BER, propose a
factor-of-two band with enough bits to resolve it; require the 95% confidence
interval to support the band. Zero observed errors are an upper bound,
not proof of zero BER. If the capture cannot resolve the gate, mark
**inconclusive**, not pass. The current link-budget run cannot qualify BER.

For a first review, provide a table with session/pair ID, RIS state, RX
reference RSSI in dBm, SNR in dB, errors and compared bits, plus the scene
and radio configuration. No real device was connected or controlled here.
