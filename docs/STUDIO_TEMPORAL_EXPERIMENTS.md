# Studio — temporal execution and scientific experiments

These additive workspaces use the same typed component engine and native
WaveFlow numerical kernels as the 22 migrated reference experiments. They do
not replace the immutable reference checks or certify measured accuracy.

## Temporal simulation

1. Open a wired graph (e.g. Component graph · RF steering) and choose **Temporal**.
2. Set the number of ticks and time step, optionally configure constant
   world-frame velocity for a UE or Human component, and run the timeline.
3. Inspect the time/seed, actual per-tick node artifacts and commanded angles.
   Export the evidence before changing the canvas.
4. For a delayed control path, wire a component emitting a **beam-command**
   into Control Delay and connect its output to the receiving RIS or controller.
   Set the initial azimuth in its inspector. The same-tick dependency graph
   must be acyclic after removing the incoming delay dependencies.

The first tick is at `t = 0`; tick `k` evaluates at `t = k × dt_s`. A constant
velocity moves an object from its original position by `v × t`. The initial
delay output is the configured beam angle; the output at tick `k > 0` is the
command captured at the end of tick `k−1`. All delay captures commit together
only after same-tick work finishes. Delay state is local to the request and
reset for a new run; it retains executable beam angle, target IDs and
fixed-panel settings, not the upstream solver diagnostics. A regular
`graph-run` rejects a Control Delay; it does not silently ignore it.

Each tick uses `(settings.seed + k) mod 2^32`, with explicit component seed
settings retaining their meaning. This is **not a time-correlated channel**,
continuous-time or real-time hardware simulation. Synthetic radar can consume
target velocity unless its own override is set. Specialized batch studies
remain batch computations rather than live synchronized streams.

Bounds: 1–64 ticks, 0.001–10 s step, 512 total component executions, 16 total
heavy component executions, 512 candidate route evaluations, 24 MB cumulative
temporal evidence. Velocity is ±100 m/s per axis, only for existing UE/Human/IQ Receiver
IDs; position remains within Studio's ±10000 m bounds. Underlying graph and
native component limits still apply.

![Temporal clock and motion](studio/maturity/01-temporal-clock.jpg)

![Timeline and selected tick](studio/maturity/02-temporal-timeline.jpg)

![Explicit unit-delay feedback cycle](studio/maturity/05-delay-schematic.jpg)

![Two-delay atomic state at tick 1](studio/maturity/06-delay-evidence.jpg)

### API request

Send the usual project snapshot and the following additive fields to the
existing authenticated `POST /studio/api/run` endpoint:

```json
{
  "action": "temporal-run",
  "temporal_config": {
    "steps": 5,
    "dt_s": 0.1,
    "velocities_m_s": {"UE1": [1, 0, 0]}
  }
}
```

The response includes the `waveflow-temporal-v1` evidence, tick graphs,
positions, seeds, initial/final delay states, warnings and configuration
fingerprints. Node and edge evidence belongs to the selected tick, not the
initial static canvas.

## Scientific experiment manager

1. Open **Experiments**. Select a static graph or temporal run (final tick).
2. Declare one or more factor levels for existing scalar parameters or x/y/z
   coordinates. Zero factors is a repeated-seed baseline.
3. Enter distinct unsigned 32-bit seeds and one or more named scalar metric
   selectors. Each metric identifies a graph node and a path inside its actual
   node record (for example `summary.snr_dB` on a UE).
4. Run the Cartesian product. Inspect raw observations and case-level sample
   mean, sample SD and standard error. Export CSV for analysis and JSON to
   retain the complete manifest and trial fingerprints. No canvas values are
   modified by a study.

The same seed list is reused for all factor combinations to support paired
comparisons. A single run per case yields null SD and standard error. These
statistics are **descriptive**, not a confidence interval or proof of
independent replicates, statistical significance or measured generalization.
Component-level seeds and deterministic models may ignore the varied project
seed. Temporal sequences can overlap; select nonoverlapping seed sequences
when relevant. Timing metrics are not deterministic scientific predictions.
Temporal metric extraction explicitly uses the final tick, not the mean over
all ticks. Invalid or nonfinite metrics fail the study rather than silently
omitting a trial. Use the manifest with the same code and dependency versions
for replay; a configuration SHA-256 alone is not a code/version attestation.

Bounds: up to four factors, eight levels per factor, eight metrics and 32
Cartesian case × seed runs, 192 total component evaluations, eight heavy block
evaluations, 256 native candidate route evaluations and 24 MB cumulative child
run evidence/report size. Native component limits remain applicable.

![Factorial experiment design](studio/maturity/03-experiment-design.jpg)

![Native RF case summaries and seed-level results](studio/maturity/04-experiment-results.jpg)

### API request

```json
{
  "action": "experiment-run",
  "experiment_config": {
    "action": "graph-run",
    "seeds": [42, 43],
    "factors": [{"node_id": "AP1", "field": "params.powerDbm", "values": [10, 20]}],
    "metrics": [{"name": "snr_dB", "node_id": "UE1", "path": ["summary", "snr_dB"]}]
  }
}
```

The request also includes the normal wired project snapshot. For a temporal
study, set the nested experiment action to `temporal-run` and supply the same
top-level `temporal_config` as above. Factor fields must be coordinates or
existing scalar parameters of the same type; metrics resolve only paths in
`summary` or `outputs`, with nonnegative integer indices for arrays. No
arbitrary expression or file/URL execution is supported.

`waveflow-experiment-v1` retains the executable project inputs (including
local data/model values), normalized configuration, runtime package versions,
seed-level rows, case summaries, CSV, and actual graph/temporal hashes. It does
not retain every child graph; rerun a trial for full node evidence. Exported
CSV sanitizes spreadsheet formula-like text; JSON retains original values.

### Verification

```bash
npm ci --prefix studio
npm run build --prefix studio
python -m pytest tests/test_studio_temporal.py tests/test_studio_experiments.py -q
python -m pytest tests -q
PYTHONPATH=. python tools/studio_migration_audit.py
python -m playwright install chromium
PYTHONPATH=. python tools/studio_maturity_smoke.py --screenshots
```

Final local backend regression: **1,135 passed** (65 new focused tests), two dependency/fixture deprecation warnings; all authenticated browser regression scripts passed, including seven maturity stages and the 22 reference graphs. The distributable wheel was built and checked from a clean checkout.

A comparison with the independently captured pre-maturity graph checkout
(7e18246ded54e5f1f4a81bb6f9b725b7a6f22910, identical local source tree) found
22/22 template parity: 198 unchanged criterion records, 2,268 numeric result
leaves and 260 other result leaves, with zero maximum absolute or relative
numeric delta after excluding elapsed-time fields. Outcomes remain 18 PASS,
two known benchmark discrepancies and two DATA REQUIRED. See the
[phase-one parity evidence](studio/maturity/template-parity.json) and
[original migration audit](STUDIO_TEMPLATE_MIGRATION.md). Browser evidence
above is generated by actual authenticated runs, not mockups.
