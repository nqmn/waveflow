# Reference template migration and numerical parity

All 22 editable reference copies now execute via the typed component scheduler.
The migration preserves the original numerical methods and the immutable reference
JSON manifests in `app/reference_templates`. It does not replace physical,
published, or learned algorithms with a generic approximation to obtain a pass.

## How to reproduce

1. Load a reference template in Studio.
2. Inspect the migrated schematic. Change a component, its parameters or compatible
   connections as appropriate.
3. Select **Run simulation** or **Run graph**.
4. Inspect **Research results**, **Graph results**, then **Validate results**.
   Validation scores the graph's actual research-result artifact against the
   original frozen criteria. It never dispatches the legacy reference action
   as a fallback.
5. Export the graph evidence and validation report.

The native scientific methods are still available through legacy Studio actions
for compatibility and comparison. Reload an old saved reference copy from the
catalog to obtain its migrated layout; old designs are not silently rewritten.

## Numerical comparison

The pre-migration evidence was captured from the unchanged component-engine
revision `7348f97363cd3a02ae7a5cdc2d18d4f1fbf66f39`. Each migrated default graph
was executed and scored against the same original manifest and compared against
that capture. The [machine-readable parity report](studio/template-migration-parity.json)
records each criterion and the recursive baseline-result comparison.

- All 22 result states match.
- All 198 criterion records match, including expected discrepancies and checks
  not run because measured data is absent.
- All 2,268 numeric result leaves match exactly in the local audit
  (maximum absolute and relative difference: 0).
- All 260 other result leaves match. Three elapsed-time fields in each CSI
  result are deliberately excluded; latency is not a scientific prediction.
- Numerical regression allows relative tolerance 1e-9 and absolute tolerance
  1e-12 to accommodate numerical-library differences across environments.

The regression reruns both the original and the migrated method without the
precomputed capture:

```bash
PYTHONPATH=. python tools/studio_migration_audit.py
python -m pytest tests/test_studio_template_migration.py -q
```

A parity pass is equivalence to the **existing numerical implementation**, not
independent physical validation or evidence of a new algorithm's accuracy.
The original benchmark status remains 18 PASS, two known discrepancies and
two DATA REQUIRED; authentic DeepSense and JRDB data are still necessary.

## Regression and evidence

The full backend suite passed 1,069 tests (one skipped); 47 tests were added.
Authenticated browser tests executed all 22 migrated templates and verified
their graph result and validation fingerprint; eight graph smoke stages and all
12 wizard workflows passed. Production frontend build and wheel inclusion
passed. The 71 refreshed screenshots include 22 migrated schematics and 22
validation reports, plus reference plots and graph evidence.

## Migration boundaries

The reusable components include RF diagnostics, explicit measurement replay,
synthetic detector training, trajectory/synchronized sensor stages, multiuser
channel/GNN methods, dataset-backed beam ranking/distillation and CSI policy
scoring. Complex training, finite tracking, and coherent field studies may
execute as a single bounded scientific batch component; they are not a general
stateful or live-hardware runtime. General arbitrary serial/coherent RIS
propagation is not implied by the coherent reference analysis block.

See [component coverage](STUDIO_COMPONENTS.md) and
[reference experiments](STUDIO_TEMPLATES.md) for method details and original
benchmark limitations. Current screenshots are in
[studio/references](studio/references).
