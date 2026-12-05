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
| `dataset-generate` | Generate and attach an RF dataset using the configured builder |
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

## 9. Generate RF datasets and train ML

Choose **Dataset Generator + ML** from the presets (or drag a Dataset
Generator from Sensor & AI). Wire its Rows port to Preprocessing, then
ML Predictor and Prediction Output.

![Dataset generator component and editable RF parameters](studio/dataset/01-generator-schematic.jpg)

1. Select the generator and set its builder mode, sample count, seed, spatial
   bounds and RF parameters. These are generator settings, separate from
   Environment 2D / Scene 3D and the live link inspector.
2. Click **Generate dataset** (or type `dataset-generate` in the Studio
   terminal). The table is attached to this project automatically.
3. In **Dataset**, inspect statistics, feature distributions, all rows and
   the recorded generation settings. **Export dataset CSV** creates a
   table compatible with both native CLI training scripts and Studio's ML
   input; **Export dataset JSON** also retains provenance.
4. Select **Use suggested features** to set native pre-decision features and
   the `best_angle` regression target, or choose your own feature columns.
   Click **Train model**, then **Use trained model** to attach the model.
5. Set a new generator seed, click Generate dataset again, then **Run
   prediction** using the frozen model. Keep the same builder/label semantics,
   RF conditions and input feature schema for comparable experiments.
6. To load in another project, open **ML Predictor workflow**, select
   **Import CSV** or **Import dataset JSON**, configure the feature and target
   columns using **Use suggested features** (or import a compatible frozen model), then Train model or Run
   prediction. **Save project** preserves both the table and model.

![Generated dataset and provenance](studio/dataset/02-dataset-viewer.jpg)

![Feature distribution and paginated dataset rows](studio/dataset/06-dataset-distribution.jpg)

![Training directly on the generated table](studio/dataset/03-training-results.jpg)

![Frozen inference using newly generated samples](studio/dataset/04-frozen-inference.jpg)

![Separate ML workflow with imported CSV](studio/dataset/05-csv-reloaded.jpg)

Example (RIS-aware, 100 rows, seed 42, Random Forest, 11 suggested features,
75/25 holdout): MAE 4.79°, RMSE 8.83°, R² 0.9893. On a fresh 100-row dataset
with seed 43, frozen inference yields MAE 8.66°, RMSE 20.56°, R² 0.9526.
Loading the exported CSV and model into a separate ML project reproduces
the predictions and fingerprint. Re-training from the same exported CSV
with the same settings reproduces the learned parameters. This is a
synthetic geometry-label benchmark, not measured beamforming accuracy.

| Mode | Native source | Label `best_angle` |
| --- | --- | --- |
| RIS-aware | [dataset_builder.py](../controller/beamsweeping/ml/tools/dataset_builder.py) | Signed geometric deflection, 31 columns |
| Stratified | Same builder, spatial bins | Signed geometric deflection, 31 columns |
| Static | [dataset_builder_static.py](../controller/beamsweeping/ml/tools/dataset_builder_static.py) | Unsigned geometric deflection with fixed AP/RIS, 33 columns |
| SimRIS | [dataset_builder_simris.py](../controller/beamsweeping/ml/tools/dataset_builder_simris.py) | Signed simulated near-optimal beam deflection, 34 columns |

Limits: 1–5,000 generated rows (8+ to train); stratified is capped by the
number of distinct feasible bin combinations (default 507 before angular
filtering; change the bins or reduce sample count if needed); SimRIS up to
200 rows, 16×16 elements, scan step 5–30°. The SimRIS native probe calibration
uses a fixed RF budget (20 dBm, 3+3 dBi gains, 20 MHz, 6 dB NF); its 0.5 dB
near-maximum tie-break uses geometric aim. All modes use the actual Python
CLI builder functions, with bounded settings and their original columns.

Reproducibility: the JSON table and saved project record the effective
parameters, seed, mode, label definition and a generation fingerprint of
the columns/rows. Editing the generator does not change an already attached
table; rerun explicitly. CSV retains numeric values, not the provenance.
An imported fingerprint is recorded metadata, not an authenticated signature.

**Research caution:** these are simulations, not measured RF datasets. The
native labels are relative deflection, not absolute azimuth; the Studio
azimuth controller refuses `best_angle`. Avoid using UE truth coordinates,
departure-angle trig, aligned-link SNR/RSSI, and oracle diagnostics as
features for a UE-blind predictor. The common preset's `d_ris_ue` assumes an
independent range measurement; use the suggested native probe features in
dynamic modes. Static mode has no probe SNR columns. A held-out row split or
separate seed does not prove independent physical-scene or hardware
generalization. General parameter sweeps over arbitrary RF graphs,
measurement capture and live sensor generation remain separate future
components.
