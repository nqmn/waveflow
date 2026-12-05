# WaveFlow Studio — Quick Guide

An experimental browser workspace for designing, simulating and inspecting RIS-assisted wireless systems. Studio uses WaveFlow's existing Python runtime and is available on the feature branch, not the published 2.0 release.

## 1. Start

```bash
git clone -b feat/waveflow-studio-v2.1 https://github.com/nqmn/waveflow.git
cd waveflow
pip install -e ".[web]"
waveflow web
```

Open [http://127.0.0.1:5000/studio/](http://127.0.0.1:5000/studio/). The original CLI (`waveflow`, `waveflow ui`) and legacy web GUI (`/`) still work. Use Studio on your local computer; it is not an authenticated multi-user service.

## 2. Build a project

![Studio schematic and component inspector](studio/01-schematic.jpg)

- **Left:** search the component library; drag blocks onto the schematic or click to add them.
- **Centre:** connect matching coloured ports. Drag to rearrange; zoom, pan, snap to grid and use the minimap.
- **Right:** select a component to edit its name, physical coordinates and parameters. Set the engine, link endpoints, seed and sweep settings.
- **Top:** choose a reference preset; create, undo/redo, open or export projects as JSON.
- **Bottom:** terminal, metrics, phase matrix, plots and diagnostics. Resize or collapse it; pop out instrument windows.

RF, sensor, ML and control ports are distinct. Invalid connections are rejected. RF cascade stages can be inserted directly into an existing wire.

## 3. Simulate RIS and inspect geometry

Choose **Indoor RIS** and click **Connect**. View the computed link metrics and phase states. LightRIS and SimRIS are available; metrics report which engine actually ran.

Select **LightRIS** to evaluate canvas walls. **Connect** and LightRIS-backed
**Sweep** (linear, coarse-fine and hierarchical) report the loss for AP→RIS,
RIS→UE and their sum. Each crossing subtracts the wall's configured dB from
received power and SNR; it does not change the RIS phase grid. **Direct**
uses the separate AP→UE wall check. This is a 2D penetration-loss model, not
3D blockage, scattering or wall reflections. SimRIS and the internal DE
measurement model are not covered by this wall-loss workflow. The existing
synthetic CSI Forecasting preset does not read canvas walls.

![Quantized RIS phase states](studio/02-phase.jpg)

Open **Environment 2D** to position physical nodes (metres). Open **Scene 3D** to orbit the same geometry. Moving schematic blocks does not change their physical coordinates. A dashed line represents the last computed link, not a full-wave field solution.

![2D physical network](studio/03-environment.jpg)

![3D physical scene](studio/04-scene.jpg)

## 4. Analyse signals

Click **Sweep** to run a native beam sweep; **Direct** to run the direct-link estimator; or **Paths** to calculate network routes.

![Beam sweep results](studio/05-sweep.jpg)

![Path search results](studio/09-paths.jpg)

Click **OFDM** to run waveform analysis. Select **Waveform**, **Spectrum**, or **Constellation** in the bottom panel.

![OFDM time-domain plot](studio/06-waveform.jpg)

![OFDM baseband spectrum](studio/07-spectrum.jpg)

![OFDM constellation](studio/08-constellation.jpg)

Plots show generated **TX source samples**, not measured RX samples. The waveform and path estimators are separate native models from the selected connection engine.

## 5. RF cascade

Choose **RF receive cascade** and click **Cascade**. Inspect gain and noise figure; drag an attenuator onto a wire to insert it into the chain, then run again.

![RF cascade analysis](studio/11-cascade.jpg)

![RF stage inserted into a wire](studio/12-insert.jpg)

The analysis uses scikit-rf with ideal matched 50-ohm stages and Friis noise calculation. Filters are currently flat-loss models, not frequency-selective Touchstone models.

## 6. Run the terminal

![Integrated WaveFlow command panel](studio/10-terminal.jpg)

Type a command and press Enter. The console uses the current GUI project.

| Command | Action |
|---|---|
| `help` | List supported commands |
| `status` / `list` | List project components |
| `connect AP1 RIS1 UE1` | RIS link |
| `direct` / `sweep` / `paths` | Direct, sweep and path analysis |
| `waveform` / `cascade` | Run OFDM or RF cascade |
| `validate` | Run topology validation |
| `ml-train` / `ml-predict` | Train and run a frozen ML Predictor |
| `ml-beam-evaluate` | Evaluate a wired predicted-azimuth RF link |
| `clear` | Clear the console |

Use Up/Down for command history. The console is a bounded WaveFlow command interpreter, not an operating-system shell.

## 7. Reference experiments and Sensor/AI

![Synthetic LiDAR reference schematic](studio/references/05-lidar-human-schematic.jpg)

Open **Reference templates** for 17 reproducible experiments with fixed criteria, actual results, tolerances and exportable evidence. LiDAR human localization, tracking and ML beam selection run on generated data through specific research actions; DeepSense and JRDB also support bounded local dataset import. SiGMA includes ideal range/Doppler radar only. Camera remains design-only; arbitrary sensor/control graph execution and live sensor integration are not supported. The standalone tabular ML graph below is an explicit bounded execution path. See the [reference experiment guide](STUDIO_TEMPLATES.md).

## 8. Standalone ML Predictor

WaveFlow trains and runs models locally. No JTMKVision or external training
service is required. Choose **ML Predictor workflow** in the presets, or
drag and wire **Dataset input (CSV) → Preprocessing → ML Predictor → Prediction Output**.

![Generic standalone ML predictor workflow](studio/ml/01-predictor-schematic.jpg)

1. Select **Import CSV** (a local file with a header), or use the clearly labelled synthetic example.
2. Select the Preprocessing block: standardize, minmax, or none.
3. Select ML Predictor: choose classification or regression, algorithm, comma-separated
   feature and target column names, group column (optional), held-out fraction and seed.
4. Select **Train model**. Inspect the held-out results. Use **Use trained model** to attach
   the frozen JSON model to the editable project. Export it separately if desired.
5. Import a new CSV with the same feature columns (targets optional) and click
   **Run prediction**. The attached model applies its saved preprocessing without fitting again.

![Held-out ML metrics](studio/ml/02-predictor-training.jpg)

![Frozen model prediction on new feature rows](studio/ml/03-predictor-inference.jpg)

Supported algorithms: Decision Tree, Random Forest, k-NN and MLP
(classification/regression); Logistic Regression (classification only);
Ridge (regression only). Regression supports multiple numeric targets.
Numeric input features, local CSV (maximum 5,000 rows, 64 columns, 32 features; 8–5,000 rows for training), group-disjoint evaluation where group
IDs are supplied. A random row split alone does not establish independent
scenes. The synthetic example is not a measured dataset. The model JSON
contains fitted numeric parameters and preprocessing; no arbitrary
code, pickle, ONNX or PyTorch model loading. Save Project preserves the
attached table and model; keep sensitive input and trained artifacts local.

### ML-driven beam evaluation

Choose **ML beam regression workflow** or wire one Predictor control output
to a Beam Controller and connect it to a RIS control input. The RF chain
must explicitly contain a unique AP → RIS → UE connection. Set controller
policy to `predicted-azimuth`; select a regression target in absolute
azimuth degrees (RIS +X reference) and the zero-based prediction row.
Train, attach the frozen model and use an independent feature-only CSV
observed for the physical scene. Select **Evaluate ML beam**.

![ML controller and native RIS connection](studio/ml/04-ml-beam-schematic.jpg)

![Native RF comparison of predicted and geometric beam](studio/ml/05-ml-beam-results.jpg)

The same native RF engine and geometry evaluate the learned angle and the
geometric baseline. Inspect commanded/applied angle, circular angle error,
SNR, regret, model fallback and phase preview. This is not a fixed-panel
per-element phase executor, hardware validation, or a generic RF graph
runtime. Classification beam IDs are not silently interpreted as degrees.
See the [component audit and roadmap](STUDIO_COMPONENTS.md).

## Development

Node.js is only needed to rebuild the bundled GUI:

```bash
cd studio
npm ci
npm run build
```

Optional browser smoke test and screenshot reproduction from the repository root:

```bash
pip install playwright
python -m playwright install chromium
python tools/studio_smoke.py --screenshots
python tools/studio_predictor_smoke.py --screenshots
```

Design references: [RFChain](https://github.com/Muhammad-Yunus/RFChain), [React Flow](https://reactflow.dev/), [scikit-rf](https://scikit-rf.org/), [GNU Radio Companion](https://wiki.gnuradio.org/index.php/GNURadioCompanion), [SystemVue](https://www.keysight.com/us/en/products/software/pathwave-design-software/pathwave-system-design.html), and [Sionna](https://nvlabs.github.io/sionna/). Studio has an original interface, using React Flow and scikit-rf directly. See [third-party frontend notices](../studio/public/THIRD_PARTY_NOTICES.txt).
