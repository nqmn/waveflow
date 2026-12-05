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
| `clear` | Clear the console |

Use Up/Down for command history. The console is a bounded WaveFlow command interpreter, not an operating-system shell.

## 7. Reference experiments and Sensor/AI

![Synthetic LiDAR reference schematic](studio/references/05-lidar-human-schematic.jpg)

Open **Reference templates** for 17 reproducible experiments with fixed criteria, actual results, tolerances and exportable evidence. LiDAR human localization, tracking and ML beam selection run on generated data through specific research actions; DeepSense and JRDB also support bounded local dataset import. SiGMA includes ideal range/Doppler radar only. Camera remains design-only; arbitrary sensor/control graph execution and live sensor integration are not supported. See the [reference experiment guide](STUDIO_TEMPLATES.md).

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
```

Design references: [RFChain](https://github.com/Muhammad-Yunus/RFChain), [React Flow](https://reactflow.dev/), [scikit-rf](https://scikit-rf.org/), [GNU Radio Companion](https://wiki.gnuradio.org/index.php/GNURadioCompanion), [SystemVue](https://www.keysight.com/us/en/products/software/pathwave-design-software/pathwave-system-design.html), and [Sionna](https://nvlabs.github.io/sionna/). Studio has an original interface, using React Flow and scikit-rf directly. See [third-party frontend notices](../studio/public/THIRD_PARTY_NOTICES.txt).
