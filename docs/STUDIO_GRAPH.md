# Universal component execution engine

Studio executes a typed, finite component graph using the existing Python
simulator. All 53 palette types have handlers: the original 44 stateless types (including 18 reusable research components for all 22 migrated reference templates), eight baseband I/Q types, and the temporal-only Control Delay. Frozen expected values remain separate from the editable graphs.

## Quick start

1. Start Studio and sign in (see [Studio guide](STUDIO.md)).
2. Choose **Component graph · RF steering**. AP → RIS → UE supplies the RF
   path; Codebook → Phase Controller → RIS supplies control; UE → RF Metrics
   captures native results.
3. Select **Run graph** (or enter `graph-run` in the integrated terminal).
4. Open **Graph results** to inspect the execution order, artifact kinds,
   per-node outputs, warnings and graph fingerprint. Expand an artifact
   to export its JSON, dataset CSV or frozen model when available.
5. Export graph evidence before editing. Evidence is tied to the exact project
   snapshot. Editing/importing invalidates the previous result.

![RF steering graph](studio/graph/01-wired-rf-steering.jpg)

![Executed components and evidence](studio/graph/02-graph-execution.jpg)

![RF metric rows from the UE](studio/graph/03-rf-metric-artifact.jpg)

## Sensor, ML and control

The sensor graph preset shows LiDAR, camera and radar observations flowing into
Preprocessing. A geometric LiDAR prior uses **explicit known-target association**
to estimate position. The controller converts it to absolute azimuth for one
RIS; native RF results are captured downstream. Camera/radar observations are
retained in the snapshot, not claimed to improve this LiDAR-only estimate.
Other synthetic LiDAR workflows use the existing learned detector.

![LiDAR and RF component graph](studio/graph/04-lidar-ml-rf-graph.jpg)

![Sensor/control execution evidence](studio/graph/05-lidar-graph-results.jpg)

![Multi-sensor graph](studio/graph/07-multisensor-steering.jpg)

For tabular/CSI graphs, wire Dataset Generator or Data Input → Preprocessing →
ML Predictor → Prediction Output. Use explicit feature and target columns and a
group-disjoint or purged temporal holdout when appropriate. Data Input and ML
Predictor can each have node-specific attached artifacts. Train mode creates
a frozen model; **Use model in project** attaches it to that predictor and
switches to predict mode. Run the graph again for inference without retraining.
A controller accepts supported azimuth regression or position estimates, not
arbitrary classifier labels.

![CSI frozen-model artifact](studio/graph/06-csi-frozen-model.jpg)

![Frozen inference](studio/graph/08-frozen-inference.jpg)

### Sensor replay

Set a LiDAR, Camera or Radar node's Execution mode to Local replay and load a
bounded local JSON object in its inspector. Example radar observation:

```json
{
  "schema": "waveflow-sensor-replay-v1",
  "sensor_type": "radar",
  "source": "local example, not a measurement",
  "record": {"detected": true, "range_m": 4.2, "radial_velocity_m_s": -0.3}
}
```

Camera accepts `detected`, `azimuth_deg`, `elevation_deg` when detected;
radar accepts range and radial velocity when detected. For no detection use
`{"detected": false}`. LiDAR accepts `{"points_xyz_m": [[1, 2, 0.5]]}`.
Replay does not fetch remote data, infer labels, or certify measured provenance.
Replay is a single observation frame, not a continuous live sensor stream.

## Execution contract

- Backend validates explicit port handles and domains (RF, sensor, ML, control, I/Q, TX reference),
  unique edges, required inputs, per-port cardinality and all-domain cycles.
- Nodes execute once in topological order, with stable node-ID ordering for
  independent nodes. Fan-in is explicitly declared by the registry, including UE, Preprocessing, RF Metrics, specialized research blocks and the I/Q coherent combiner.
  Wall and Human are context-only nodes.
- Edges carry actual typed in-memory artifacts, with inspectable summaries,
  execution order and SHA-256 of executable inputs. No arbitrary code runs.
- Bounded limits: 48 nodes, eight heavy blocks, 24 MB graph evidence and 8 MB
  graph request; native per-operation bounds also apply.
- Wireless RF candidates are independently evaluated through existing link
  engines and selected on SNR; no serial or coherent multi-RIS propagation is
  implied by those legacy RF connections. The separate I/Q domain supports coherent direct/reflected path summation. Check the native engine-used and fallback metadata. The fixed-panel
  diagnostic uses an ideal quantized far-field model separate from native SNR.
- Wired RF is a matched flat-loss cascade. OFDM and path selection are native
  analysis blocks. The separate [complex baseband engine](STUDIO_BASEBAND.md) supports finite complex samples, pilot CSI and BER/EVM without changing the original RF artifacts.
- Sensors are synthetic geometry or bounded replay. No live device, measured
  accuracy, RGB rendering or calibrated sensor-fusion performance is claimed.
- Ordinary graph runs remain stateless, acyclic and finite. **Temporal** uses the same scheduler for each tick, cutting only incoming Control Delay dependencies and committing their state simultaneously after the tick. Continuous-time channels and hardware streaming remain outside the runtime. See [temporal and experiment guide](STUDIO_TEMPORAL_EXPERIMENTS.md).

The authenticated `POST /studio/api/run` accepts the normal Studio project
and action `graph-run`. Its response has `result`, `graph` (ordered nodes,
typed outputs and edge artifact kinds), and `warnings`. The same action
is available in Studio's bounded CLI.

## Verification and references

All 22 reference templates load as migrated component graphs, execute through
the same scheduler and retain the original calculation methods. Validation reads
the actual connected research-result output against the unchanged frozen targets.
See [the migration parity audit](STUDIO_TEMPLATE_MIGRATION.md), [reference guide](STUDIO_TEMPLATES.md)
and [component coverage](STUDIO_COMPONENTS.md). Screenshots above are captured
from real authenticated browser execution, not mockups. To reproduce:

```bash
npm ci --prefix studio
npm run build --prefix studio
python -m pytest tests/test_studio_graph*.py -q
python -m playwright install chromium
PYTHONPATH=. python tools/studio_graph_smoke.py --screenshots
```
