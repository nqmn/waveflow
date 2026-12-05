# WaveFlow Studio — Quick Guide

An experimental browser workspace for designing, simulating and inspecting RIS-assisted wireless systems. Studio uses WaveFlow's existing Python runtime and is available on the feature branch, not the published 2.0 release.

For sample-level transmitter/receiver workflows, see [Universal complex baseband](STUDIO_BASEBAND.md), including the two I/Q presets, evidence plots and exports.

## Required sign-in and administrator access

WaveFlow Studio uses one application login for Studio, Classic and their APIs.
There is no anonymous web mode, Apache Basic Auth, public registration or
self-service password reset. The application refuses to start if its private
account database has not been bootstrapped.

![WaveFlow login](studio/access/01-login.jpg)

### Administrator

1. The first administrator is created interactively by the installer or local
   bootstrap command (see [installation guide](../INSTALL.md)).
2. Sign in and click **Admin access** in Studio.
3. Under **Add user**, enter the user's email and initial password
   (12–128 characters). Deliver the password securely to the user.
4. Use **Disable** to suspend access and revoke all of that user's sessions.
   **Enable** restores access; it does not restore old sessions.
5. Open **Reset password**, enter a new password and choose **Set password**.
   The previous password and all existing sessions stop working. The
   administrator can reset their own password but cannot disable the
   administrator account. Resetting the administrator's password signs them out.

![Administrator directory](studio/access/02-admin-directory.jpg)

![Administrator-only password reset](studio/access/04-reset-password.jpg)

### User

Sign in with the assigned email and password, then use the simulation workspace.
Normal users cannot access the administrator page or account-management API.
Use **Sign out** to invalidate the current server-side session. There is no
Forgot Password or Register link. If access is lost, contact the administrator.

![Signed-in user workspace](studio/access/03-user-workspace.jpg)

[Mobile sign-in](studio/access/05-mobile-login.jpg)

Sessions expire after eight hours; passwords are salted PBKDF2-SHA256 hashes,
and the private SQLite account database persists across restarts. Login attempts
are rate-limited; repeated failures may temporarily block sign-in. For an
expired session, save/export an open project before signing in again. The
server rejects unauthenticated or invalid-CSRF API requests. Access management
does not provide isolated per-user project storage or isolated Classic state;
grant access only to trusted researchers.

## Studio appearance

The refreshed workbench uses a cobalt header, compact metric cards, separated
canvas/inspector surfaces, a consistent light and dark theme, and short
transitions for controls, dialogs and instrument views. The header signal
animation runs only while a simulation request is in flight; it is not an RF
measurement or a percentage-complete estimate. Operating-system reduced-motion
preferences disable decorative animation. Graph coordinates, typed port colours,
project files and numerical models are unchanged.

[Light workspace](studio/visual/01-light-workspace.jpg) ·
[Dark workspace](studio/visual/02-dark-workspace.jpg) ·
[3D scene](studio/visual/03-dark-scene.jpg) ·
[Reference library](studio/visual/06-reference-library.jpg)

## New Project: Guided Wizard

Click **New** to choose **Guided Wizard**, **Reference Templates**, or
**Blank / Advanced**. The wizard offers 12 starting workflows:

1. Choose a link, RF cascade, dataset/ML workflow, or reference experiment.
2. Configure the project name and seed for an editable starter. Indoor/outdoor
   is also selectable for the direct, single RIS and multi-RIS starters.
3. Review the components and the next action, then create the canvas.
   For a reference starter, the wizard loads an editable copy without
   changing the original inputs, expected values or tolerances.

You can cancel without changing the current canvas. After creating or
loading a project, **Undo** restores the previous canvas. More radio and
ML settings are available in the canvas properties. On reference projects,
use **Run simulation → Validate results**. A known published discrepancy,
such as Johari's two BER checks, is not treated as a pass.

![New Project options](studio/visual/04-new-project.jpg)

![Guided Wizard workflow selection](studio/visual/05-guided-workflows.jpg)

Browser regression: install Playwright and Chromium, then run
`PYTHONPATH=. python tools/studio_wizard_smoke.py`. The default starts a
disposable loopback Studio with a real authenticated account; this is the
GitHub Actions invocation. To use an existing test server, pass its URL
(e.g. `http://127.0.0.1:5000/studio/`); the harness prompts for test credentials.

## 1. Start

```bash
git clone -b feat/studio-access-management https://github.com/nqmn/waveflow.git
cd waveflow
pip install -e ".[web]"
mkdir -p ~/.waveflow && chmod 700 ~/.waveflow
python -m app.auth bootstrap --db ~/.waveflow/access.sqlite3
WAVEFLOW_AUTH_SECURE_COOKIE=0 waveflow web
```

Open [http://127.0.0.1:5000/studio/](http://127.0.0.1:5000/studio/) and sign in. The original CLI (`waveflow`, `waveflow ui`) is unchanged; the Classic web GUI requires the same login. The local HTTP cookie option is for loopback-only development, not server deployment. For public HTTPS use the [installer](../INSTALL.md).

## 2. Build a project

![Studio schematic and component inspector](studio/visual/01-light-workspace.jpg)

- **Left:** search the component library; drag blocks onto the schematic or click to add them.
- **Centre:** connect matching coloured ports. Drag to rearrange; zoom, pan, snap to grid and use the minimap.
- **Right:** select a component to edit its name, physical coordinates and parameters. Set the engine, link endpoints, seed and sweep settings.
- **Top:** choose a reference preset; create, undo/redo, open or export projects as JSON.
- **Bottom:** terminal, metrics, phase matrix, plots and diagnostics. Resize or collapse it; pop out instrument windows.

RF, sensor, ML and control ports are distinct. Invalid connections are rejected. RF cascade stages can be inserted directly into an existing wire.

## 3. Simulate RIS and inspect geometry

Choose **Indoor RIS** and click **Connect**. View the computed link metrics and phase states. LightRIS and SimRIS are available; metrics report which engine actually ran.

For configured wall attenuation use **LightRIS**. Connect and LightRIS-backed
linear, coarse-fine and hierarchical Sweep report the 2D losses for AP→RIS,
RIS→UE and their sum. Direct instead checks AP→UE. Ordinary SimRIS Connect
does not use explicit canvas wall loss; the separate temporal CSI builder
described below does.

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
| `graph-run` | Execute a typed component DAG |
| `temporal-run` | Execute finite graph ticks with explicit control delay |
| `experiment-run` | Execute the configured finite factorial study |
| `dataset-generate` | Generate and attach an RF dataset using the configured builder |
| `ml-train` / `ml-predict` | Train and run a frozen ML Predictor |
| `ml-beam-evaluate` | Evaluate a wired predicted-azimuth RF link |
| `clear` | Clear the console |

Use Up/Down for command history. The console is a bounded WaveFlow command interpreter, not an operating-system shell.

## 7. Reference experiments and Sensor/AI

![Synthetic LiDAR reference schematic](studio/references/05-lidar-human-schematic.jpg)

Open **Reference templates** for 22 reproducible experiments with fixed criteria, actual results, tolerances and exportable evidence. **Run simulation** (on a reference copy) and **Run graph** both execute the typed component graph. **Validate results** compares the actual research-result artifact with the immutable original criteria; it does not run a separate reference action. Specialized scientific blocks preserve their original numerical methods; their inputs and connections are editable. See the [before/after migration audit](STUDIO_TEMPLATE_MIGRATION.md). Camera supplies geometric bearing observations (not RGB images), radar supplies ideal range/Doppler and LiDAR supplies synthetic or local replay point clouds. Live sensor integration remains outside this runtime.

For graph execution, choose **Component graph · RF steering** or the LiDAR-assisted sensor graph preset, then select **Run graph**. Inspect node outputs in **Graph results**, and export the graph snapshot and execution evidence. See [graph usage and limits](STUDIO_GRAPH.md), [component coverage](STUDIO_COMPONENTS.md) and [reference experiment guide](STUDIO_TEMPLATES.md).

Use **Temporal** for a discrete clock, UE/human mobility and explicit beam-command state. Use **Experiments** for controlled parameter grids and repeated seeds. Both reuse the existing graph kernels, preserve the editable canvas, and export evidence for analysis. See the [Temporal and scientific experiment guide](STUDIO_TEMPORAL_EXPERIMENTS.md).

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

Use **Canvas Dataset + ML** for a dataset derived from the current RF
scene (see section 10), or **Dataset Generator + ML** for independent
CLI-builder sampling.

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
near-maximum tie-break uses geometric aim. The four independent CLI-builder modes use the actual Python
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
generalization. The separate [Experiments workspace](STUDIO_TEMPORAL_EXPERIMENTS.md) supports bounded parameter grids over executable typed graphs. Measurement capture and live sensor generation remain future components. Canvas-based scenario sampling is described below.

## 10. Generate a dataset from the canvas

Choose **Canvas Dataset + ML**. The example contains two parallel RIS
paths and a Dataset Generator → Preprocessing → ML Predictor → Prediction
Output pipeline.

![Canvas dataset preset and generator setup](studio/canvas-dataset/01-canvas-generator.jpg)

1. Wire AP → RIS → UE using RF ports. For multiple endpoints, choose
   the AP/UE in the link selection. Select one wired RIS or all parallel
   candidates in the generator's **RIS paths** control.
2. Use **Environment 2D** or the physical X/Y/Z inspector to edit
   positions in metres. Schematic drag-and-drop layout alone does not
   change the RF calculation. Set AP power/frequency, RIS size/phase bits
   and the channel engine normally.
3. Select the Dataset Generator, use **Canvas scenario**, and configure
   sample count, random seed, position sampling and offset limits. Optional
   frequency/power sweeps and wall translation are available. Click
   **Generate dataset** or type `dataset-generate` in the Studio terminal.
4. Inspect **Dataset** for the labels, candidate mapping, actual
   engines, assumptions, scene snapshot and full-precision table. Click
   **Use suggested features**, then **Train model**. Use a new seed or
   a separate scene for a more meaningful evaluation; keep the features
   and candidate ordering compatible with the frozen model.
5. Export CSV for a separate ML workflow, or JSON to retain all
   provenance. Save the project to retain the dataset and frozen model.

![Physical RF environment](studio/canvas-dataset/07-physical-environment.jpg)

### What varies?

| Setting | Behaviour |
| --- | --- |
| AP and candidate RIS panels | Fixed physical coordinates and configured RF properties; only wired AP → RIS → UE paths are evaluated. |
| Position | Fixed, seeded random, grid or linear trajectory over offsets relative to the UE or chosen Human marker. |
| Human | Receiver is co-located with the sampled human position. This is an idealized independent position input, not human detection, LiDAR data or body blockage. |
| Frequency / TX power | Fixed in the scene or a deterministic linear sweep over samples. |
| Walls | Fixed or translated together; LightRIS applies two-hop intersected-wall attenuation once in the native link budget. SimRIS Connect does not consume this explicit wall-loss model. |
| Engine | Native LightRIS or SimRIS connect, using a reproducible channel seed per sample; actual engine and fallback are recorded. |

![Dataset with scene provenance](studio/canvas-dataset/02-scene-dataset.jpg)

![Physical positions saved in the dataset snapshot](studio/canvas-dataset/08-scene-snapshot.jpg)

For a human trajectory, add a **Human target**, select its physical
position, and choose **Human marker** and **Trajectory** in the generator.
This does not require or simulate a LiDAR point cloud.

![Human marker sampling configuration](studio/canvas-dataset/09-human-trajectory.jpg)

Limits: up to four candidates, 200 samples / 600 link evaluations
for LightRIS or 60 samples / 180 link evaluations for SimRIS.
The four original CLI builders retain their existing limits. The preset
uses 100 samples and seed 42: both panels are evaluated (200 LightRIS
links), producing a 100 × 35 table with class counts 54 / 46.

### Labels and ML

- **One RIS:** `beam_azimuth_deg`, the applied automatic geometry beam
  direction in degrees (regression).
- **Parallel RIS:** `best_ris_index`, the zero-based ID of the candidate
  with highest simulated SNR (classification). The JSON records the
  index-to-panel mapping. This is independent-link selection, **not**
  coherent multi-panel beamforming or fixed-panel beam-codebook optimization.
- Inspect per-panel SNR, received power, applied beam, actual engine
  (0 = LightRIS, 1 = SimRIS), fallback flag and wall loss (dB). Suggested ML inputs are pre-decision position
  and scenario parameters, not those post-decision outputs.

![Inspect observed target distribution](studio/canvas-dataset/03-target-distribution.jpg)

![Train a classifier on the generated scene](studio/canvas-dataset/04-canvas-ml-training.jpg)

![Reload generated CSV in a standalone ML workflow](studio/canvas-dataset/05-csv-reloaded.jpg)

![Train an azimuth regressor with one RIS](studio/canvas-dataset/06-single-panel-regression.jpg)

**Reproducibility:** the exported JSON stores the scene, generation
parameters and fingerprints. Exporting CSV preserves numeric values but
not scene provenance. A generated table is a snapshot; changing a canvas
node does not change the attached table until generation is run again.
The samples use actual native simulation; the model may automatically
reorient a RIS normal; SimRIS uses its native stochastic assumptions
(including its default direct-path term) and does not apply explicit wall
loss. Sweeps are synchronized linear schedules, not a Cartesian product.
Treat labels as synthetic supervision, not RF measurements. Known-position
ML requires independent position sensing; row holdout in one scene is not
out-of-scene or hardware validation. No live LiDAR or arbitrary RF graph
execution is provided by this mode.

Browser verification and screenshot reproduction:

```bash
python tools/studio_canvas_dataset_smoke.py --screenshots
```

## 11. CSI forecasting from canvas

Use **CSI Dataset + ML** or select the Dataset Generator's
**CSI time series** builder. Unlike the original canvas dataset's independent
channel snapshots, this mode evolves complex channels along continuous
receiver trajectories.

![CSI dataset generator](studio/csi/01-csi-generator.jpg)

1. Wire AP → RIS → UE, choose SimRIS and matching 28/73 GHz RF settings.
2. Set the number of trajectories, frames per trajectory, time interval,
   speed, heading, history length and forecast horizon. The default
   example uses a small fixed installation and multiple reproducible
   trajectories. Optionally use two parallel RIS candidates, grouped
   channel sounding, or a moving Human marker with idealized LiDAR. The adapter requires
   fixed power, frequency and walls. Add a **Wall** on the canvas and set its
   attenuation in dB; the moving UE can enter or leave the wall shadow.
3. Generate the dataset. The raw CSI frames and causal lag windows are
   separate exports. The real and imaginary components use a declared,
   fixed factor of 1e6.
4. Select **Use suggested features**, choose a regression algorithm and
   click **Train model**. The predictor uses a trajectory-disjoint holdout
   (or a chronological holdout with overlapping history/target windows
   purged). Compare forecast NMSE and complex RMSE with a persistence
   baseline that predicts the last observed channel.
5. Use trained model, export the numeric model JSON, and run frozen inference
   on compatible unseen trajectories. Freeze before evaluating a new seed
   or a different installation; a holdout within one installation is not
   evidence of measured or cross-site generalization.

![CSI windowed dataset and metadata](studio/csi/02-csi-dataset.jpg)

![Forecasting and persistence metrics](studio/csi/03-csi-forecasting.jpg)

![Frozen forecast and result inspection](studio/csi/04-csi-frozen-inference.jpg)

### Prepare an existing CSI dataset

In a standalone **ML Predictor workflow**, import the raw CSI CSV/JSON.
The raw format has one ordered frame per trajectory and step:

```csv
trajectory_id,step,time_s,csi_ris1_re,csi_ris1_im
0,0,0.000,1.2,-0.4
0,1,0.002,1.1,-0.5
```

Use the **raw** export to retain the original CSI sequence.
This is only a schema example; more frames are required for the selected
history/horizon. Each trajectory begins at step 0 and relative time 0.
Use contiguous, equally spaced samples and complete real/imaginary pairs.
Convert external complex coefficients to the documented 1e6 scale first.
Optional contemporaneous LiDAR position observations use
`lidar_x_m,lidar_y_m`. No future observations or trajectory IDs enter
the suggested model inputs. The system does not authenticate imported raw
measurements.

Set history and horizon in **Preprocessing** and click **Prepare CSI
windows**. Use the suggested features and train, or import a compatible
frozen model. The same reusable conversion performs the native generator's
window construction. CSV may be loaded directly from either raw or
already-windowed export; JSON preserves provenance.

![Raw CSI import and sequence settings](studio/csi/05-raw-csi-preprocessing.jpg)

![Windowed data prepared from imported raw frames](studio/csi/06-prepared-csi.jpg)

![Independent model and CSV frozen inference](studio/csi/07-csi-csv-replay.jpg)

### Physical model and validation boundary

The time-varying adapter reuses the native deterministic SimRIS LOS
channel matrices and array/path-gain conventions. Distance-dependent
phase evolution and a persistent, reduced Rician spatial-fading model
provide a causal time series. At each frame the adapter applies the same
2D ray/segment intersection rule as LightRIS. It scales complex amplitude
by `10^(-loss_dB/20)` independently for AP→UE and AP→RIS→UE before summing the
paths. The raw and prepared dataset provenance records the maximum applied
loss and affected frame count by path; no wall-oracle columns become ML
inputs. This models only penetration loss, not reflections, diffraction,
body scattering, wall height or material/frequency dependence. Wall-edge
crossings can be abrupt; the smooth Doppler bound does not cover them.
Canvas RIS normal/FOV is not modeled; native scenario orientation is used.
It is not a complete 3GPP spatially
consistent model, ray tracer or measured channel simulator. The grouped
SISO phase policy controls an idealized contiguous subset of RIS elements
using equal within-group weights. Effective channel coefficients under
fixed weights cannot be used as if they were individually sounded element
channels. CSI inputs are ideal channel observations (not pilot-estimation
validation); the idealized LiDAR position measurement assumes association
with one known human and is not a detector.

WaveFlow reports the actual held-out model and persistence results. The
reference library's templates 18–22 verify reproducible temporal/physical
invariants and an upper bound from a specified discrete phase codebook,
not an arbitrary required ML accuracy or paper reproduction. Existing
tabular regressors (Ridge, RF, KNN, MLP and decision trees) provide
baseline models; sequence neural architectures such as LSTM, GRU and
Transformer are not yet part of this integration.

Resource bounds: 8–200 frames per trajectory, 1–12 trajectories, up to
1,600 native frame/link evaluations, RIS array side 2–16, up to two
parallel panels or a single panel with 2–3 groups, and 32 features / 8
real-valued targets. The sample interval must satisfy the model’s
conservative Doppler Nyquist bound.

See [CSI references](STUDIO_TEMPLATES.md#temporal-csi-forecasting-1822) for the five examples.

```bash
python tools/studio_csi_smoke.py --screenshots
python tools/studio_reference_smoke.py --screenshots --start 18
```
