# WaveFlow Studio — component coverage audit

WaveFlow is a standalone RF, RIS and AI/ML research simulator. No dependency on
JTMKVision is required. A **component** here means a reusable, configurable node
whose connections have defined data semantics, not merely a schematic icon or
a simulation command.

## What actually executes

| Component / capability | Status | Execution boundary |
| --- | --- | --- |
| AP, passive RIS, UE, wall | Native simulation | Link endpoints, positions and settings drive LightRIS / SimRIS, direct-link and path analyses. RF schematic wires are not a general wireless graph executor. |
| RF Source, Amplifier/LNA, RF Filter, Attenuator, RF Receiver | Wired execution | A complete unbranched source-to-receiver chain is validated and cascaded with scikit-rf; ideal matched stages and flat loss, not frequency-selective or full-wave components. |
| Dataset Generator | Canvas scenarios + native CLI builders | Bounded AP → RIS → UE scene sampling, complex CSI time series (reduced temporal SimRIS LOS adapter), and four independent native builders; reproducible provenance and CSV/JSON export into the same ML graph. |
| Data Input, Preprocessing, ML Predictor, Prediction Output | Bounded generic ML pipeline | Local or generated tabular input, reusable raw CSI → lag windows, leakage-safe temporal holdout, configured feature/target columns, preprocessing, supervised training and frozen-model inference. Prediction Output is a numeric/label sink; the separate RF bridge below accepts only azimuth regression. See the ML Predictor workflow in the [Studio guide](STUDIO.md). |
| Preprocessing, ML Inference (legacy reference nodes) | Reference-scoped | Preserved for the original 17 reference templates; existing reference models do not automatically become the generic ML Predictor. |
| Human target, LiDAR | Reference-scoped | Synthetic LiDAR, tracking and beam experiments (05–07), simplified sensing and/or dataset adapters (12–17); no arbitrary live sensor execution. |
| Radar input | Reference-scoped | Ideal range / Doppler in the SiGMA template (16), not an independent radar simulator or hardware stream. |
| Beam controller | Bounded wired RF bridge and reference-scoped | `ml-beam-evaluate` uses a frozen numeric azimuth regression prediction (selected row and target) via the controller to one RIS on a wired AP → RIS → UE path, evaluating native link results versus the same-scene geometric baseline. This is not fixed-panel per-element phase execution, arbitrary RF graph execution or hardware control. The existing references retain their own beam algorithms. |
| Camera input | Planned | Design node only; native CLI vision algorithms exist, but Studio has no generic camera stream or calibrated image-to-world pipeline. |
| Beam sweep, path search, OFDM, phase and RF result plots | Analysis actions / result panels | Executable through a toolbar or bounded Studio CLI action; not independent wire-connected components. |

Implementation evidence: [component catalog and port definitions](../studio/src/model.ts)
and [Studio dispatcher, native-link selection, cascade and CLI](../app/studio.py).
The [reference guide](STUDIO_TEMPLATES.md) records exactly what each template
validates, including data requirements and discrepancies. A successful reference
validation is not evidence of general graph execution.

Dataset Generator is a reusable source supporting targeted canvas position, frequency, power and wall sweeps, not an arbitrary-graph parameter-sweep or measurement-capture executor. Dataset inspection/export and feature selection/train-test splitting are supplied by Studio views and ML configuration, not additional graph nodes.

## Existing native capabilities that are not reusable Studio nodes yet

| Priority | Candidate node / block | Existing implementation to reuse | Outstanding work |
| --- | --- | --- | --- |
| P0 | **Beam Decision Adapter expansion / Phase Controller** | [RIS phase manager](../controller/ris_phase/phase_manager.py), [beamforming engine](../controller/beamforming/engine.py), native link action | Extend beyond the bounded azimuth-regression bridge: support beam indices, elevation/coordinates or phase vectors, validate FOV, codebook index and phase count/quantization; evaluate fixed-panel phase response and multiple panels explicitly. |
| P0 | **Native Beam Predictor / Beam Sweep** | [ML predictor registry](../controller/beamsweeping/ml/__init__.py), [ML-guided sweep](../controller/beamsweeping/algorithms/ml_guided_sweep.py), [algorithm registry](../controller/beamsweeping/registry.py) | Expose native predictors and sweep controls independently of tabular ML; distinguish geometry fallback from a loaded model. |
| P0 | **CSI / RF Measurement Input** and **RF Metric / Dataset Capture** | [CSI feedback](../core/feedback_channel.py), [UE receiver](../core/ue_receiver.py), [CSI/SNR/RSSI utilities](../utils), [SimRIS channel generator](../risnet/channels/simris.py) | Complex CSI history/windowing is available for the reduced synthetic temporal model and user-provided CSV. Native live/pilot-based CSI feedback acquisition, physical measurement provenance and stream execution remain open. |
| P1 | **General Parameter Sweep / RF Dataset Capture** | [Native dataset generators](../controller/beamsweeping/ml/tools/dataset_builder.py), native simulation and metrics | Sweep arbitrary editable RF/channel parameters and record measurements with scene IDs and provenance (the current Dataset Generator covers bounded beam-data and canvas scenario sampling only). |
| P1 | **Sensor adapters / sensor fusion** | [Synthetic LiDAR](../app/studio_sensing.py), [DeepSense](../app/studio_deepsense.py), [JRDB](../app/studio_jrdb.py), [SiGMA-inspired scene](../app/studio_sigma2026.py) | Independent LiDAR scan and radar-return nodes, dataset replay, synchronized timestamps and coordinate transforms; RGB/depth and live sensor integrations require additional implementation. |
| P1 | **Beam tracking / mobility / codebook and phase quantizer** | [Beam tracker](../controller/beam_tracker.py), [phase quantization](../controller/ris_phase/phase_quantization.py), [phase optimization](../controller/ris_phase/phase_optimization.py), [multi-RIS research](../app/studio_multiris.py) | Reusable stateful tracking, trajectory, candidate-codebook and phase blocks, with FOV, timing and multi-RIS coordination explicit. |
| P1 | **RF / OFDM baseband generator, modulator, propagation channel, demodulator / receiver** | [Waveform primitives](../core/waveform.py), [WaveformController](../controller/waveform_controller.py) | Separate the generated TX waveform, channel/impairments, RIS reflection and RX processing into typed complex-sample connections. |
| P1 | **Measurement sinks and comparator** | [Studio waveform instruments](../app/studio.py), [metrics utilities](../utils/metric_selector.py) | Reusable constellation/spectrum/time-domain plots, SNR/SINR/BER/EVM/rate outputs and ML-vs-exhaustive or geometric baseline comparisons. |
| P2 | **Antenna/array and channel models** | [LightRIS](../risnet/channels/lightris.py), [SimRIS](../risnet/channels/simris.py), [array primitives](../risnet/arrays) | Reusable channel and antenna blocks with validated dimensions, environment and model selection; explicit direct/cascaded channel outputs. |
| P2 | **Path Selection / Multi-RIS Route** | [Pathfinding registry](../controller/pathfinding/registry.py), [multi-RIS research](../app/studio_multiris.py) | Distinguish alternative panel selection, serial paths and ideal coherent parallel combination; expose routing and combining policies as nodes. |
| P2 | **Adaptive Power / Rate control, feedback / ARQ** | [Adaptive controller](../controller/adaptive_controller.py), [power controller](../controller/power_controller.py), [feedback channel](../core/feedback_channel.py), [ARQ](../core/arq_handler.py) | Stateful control-loop scheduling, delayed feedback and explicit packet/metric outputs. |
| P2 | **Frequency-dependent RF / S-parameter components** | Current [scikit-rf cascade adapter](../app/studio.py) | Touchstone input, frequency-varying filter/attenuator, mismatch, and safe network-file handling; current cascade is matched and frequency-independent. |

### Two distinct meanings of ML Predictor

The native CLI already offers beam prediction with `connect AP1 R1 UE1 --sweep 60 10 --algo ml --ml-predictor xgb`.
Its [registry](../controller/beamsweeping/ml/__init__.py) lists aliases
`default`/GMF, XGB, RF, SVR, KNN, LR, DT, LGBM, zero-offset, FC, GMF, KGMF,
VGMF and VXGB; its interface takes AP/RIS/UE names and FOV, returning top-K
local beam angles. Actual model availability depends on local weights and
optional dependencies, with fallback implemented in several predictors. The
existing Studio sweep action exposes only `linear`, `coarse-fine`,
`hierarchical` and `de` from the native registry. It does not expose every
registered algorithm or trained RF predictor.

The generic tabular Predictor instead learns from user-specified feature and
target columns, not a fixed beam-feature schema. It offers Decision Tree,
Random Forest, k-NN and MLP for classification/regression, Logistic Regression
for classification, and Ridge Regression for regression. Its frozen JSON
artifact includes preprocessing and model parameters; arbitrary ONNX, pickle
and PyTorch model imports are not provided. It is separate from the native
registry's trusted local artifacts. Only the bounded azimuth-regression RF
bridge can feed generic predictions into native link simulation; other output
semantics require a validated adapter. A numeric prediction alone is not
evidence of realized RF gain.

## Recommended next sequence

1. Expand the bounded azimuth RF bridge to fixed-panel phases and additional
   beam commands, add RF measurement / CSI components, and expose the native
   ML-guided sweep independently. Prove **measured or simulated input →
   prediction → valid RIS command → RF evaluation** with identical held-out
   scenarios, exhaustive / geometry controls and correct angle conventions.
2. Extract LiDAR/radar dataset playback, preprocessing and sensor fusion
   from reference-specific actions while preserving all 17 frozen references.
3. Promote waveform source/channels/receiver, phase/codebook and instrument
   blocks. Add stateful tracking, path and power/feedback loops only after
   their scheduling and typed-port semantics are defined.

This is an audit and roadmap, not claims that the listed P0–P2 components are
already implemented or validated. Extend only the scoped execution paths until
their physical semantics, constraints, reproducibility and tests are established.
