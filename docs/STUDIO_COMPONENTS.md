# WaveFlow Studio — component coverage

All 53 palette types have a typed execution contract (52 stateless types, one temporal-only Control Delay). Context markers
participate in scene geometry; they do not manufacture signal artifacts.
See [the graph execution guide](STUDIO_GRAPH.md) for instructions, limits and
evidence. No external ML framework service or live hardware is required.

| Component types | Executable scope |
| --- | --- |
| AP, RIS, UE (3) | Native direct and one-panel candidate links; highest-SNR selection; explicit steering settings. |
| Wall, Human (2) | Scene context for supported propagation/sensing models. |
| RF Source, Amplifier/LNA, RF Filter, Attenuator, RF Receiver (5) | Native scikit-rf matched, frequency-independent cascade with noise and gain. |
| LiDAR, Camera, Radar (3) | Synthetic observations or bounded local JSON replay. Camera approximates geometric bearing, not RGB imagery; radar is ideal range/Doppler. |
| Data Input, Dataset Generator, Preprocessing, ML Predictor, Prediction Output (5) | Per-node datasets, native builders, canvas and temporal CSI, causal windows, train/holdout and frozen numerical inference, output sink. |
| ML Inference, Beam Controller (2) | Existing synthetic LiDAR detector or explicit known-target geometric prior; validated position or numeric azimuth to RIS command. Specialized study models now have separate reusable research components. |
| Beam Sweep, Codebook, Phase Controller (3, new) | Native linear/coarse-fine/hierarchical/DE search; angle candidates; explicit/connected/indexed/fixed-panel steering commands. |
| RF Metrics, Waveform Analysis, Path Selection (3, new) | Native RF metrics as tabular artifacts, OFDM analysis and advisory native path search. |


| RF Analysis, SDR Measurement Replay, EVM/BER Analysis, Binary Quantization Analysis (4) | Wire native RF routes to configured beam/panel/LOS/AoA studies or replay explicit measured EVM/RSSI; fixed binary-array benchmark. |
| LiDAR Study Source, Calibrated LiDAR Detector, Sensor/Beam Evaluation (3) | Synthetic study observation and fitted/calibrated classifier; localization, finite tracking or learned-beam benchmark with wired RF. |
| ISAC Trajectory, LiDAR Series, Radar Series, Codebook Evaluation (4) | Synchronized finite trajectory observations and explicit candidate-codebook scoring. |
| Connected Multiuser Geometry, Multiuser Channel Audit, Multiuser GNN Trainer (3) | Resolve wired receiver set and calculate multiuser equations or train/evaluate synthetic GNN with original holdout. |
| Research Dataset, Beam Ranking Model, Pedestrian Phase Model (3) | Local dataset or explicit synthetic input; measured beam ranking, bounded distillation and pedestrian/phase batch evaluation. |
| CSI Policy (1) | Causal prepared CSI plus held-out predictor artifacts, optional raw and same-split ablation; independent policy/oracle score. |
| I/Q Transmitter, I/Q Free-space Path, I/Q RIS, I/Q Coherent Combiner, I/Q Gain, I/Q FIR Filter, I/Q Noise, I/Q Receiver (8) | Finite QPSK/16-QAM/OFDM frames, ideal scalar propagation, quantized reflection states, complex summation, pilot-only equalization, BER/EVM and CSI rows. See [baseband guide](STUDIO_BASEBAND.md). |
| Control Delay (1) | Temporal-only, typed beam-command unit delay; initial absolute azimuth, end-of-tick capture and next-tick output. |

Implementation: [backend graph contract](../app/studio_graph.py),
[RF adapters](../app/studio_graph_rf.py), [sensor adapters](../app/studio_graph_sensors.py),
[ML adapters](../app/studio_graph_ml.py) and [Studio catalog](../studio/src/model.ts).

## Remaining research and engineering extensions

| Priority | Capability | Boundary / remaining work |
| --- | --- | --- |
| P0 | Hardware and measurement input | Live RF pilots/CSI, LiDAR/radar/camera drivers, calibration, synchronized recording; current replay is a bounded observation frame, not a stream. |
| P0 | RF fidelity | Coherent direct/RIS combining and ideal per-element phase states are implemented in the separate scalar I/Q path. Serial RIS geometry, calibrated electromagnetic response, polarization, mutual coupling and MIMO tensors remain open. |
| P1 | Extended temporal simulation | Finite clock, constant-velocity UE/human/IQ receiver motion and explicit beam-command delay are implemented. General state types, adaptive power/rate, ARQ, event-driven scheduling and correlated fading remain open. Ordinary graph runs still reject cycles. |
| P1 | Baseband and S-parameters | Typed finite TX/RX I/Q frames and complex FIR stages are implemented. Continuous synchronization, fractional delay, clock/frequency offset, MIMO, coding, Touchstone and impedance/mismatch models remain open. |
| P1 | Generalized ML and sensing | Additional paper methods, authentic measured held-out datasets, calibrated image/depth and general sensor fusion estimators; observations alone do not establish fusion accuracy. |
| P2 | Native beam predictor registry | Expose trusted predictor weights and every native algorithm with explicit fallback evidence. The generic graph sweep offers four native algorithms, not the complete native ML registry. |
| P2 | Extended experiment manager | Bounded factorial graph/temporal sweeps, paired seeds, raw rows, descriptive statistics and manifest export are implemented. Formal hypothesis tests, independent replicate design, data versioning, distributed runs and experiment registry remain open. |

Generic ML Predictor supports Decision Tree, Random Forest, k-NN and MLP
(classification/regression), Logistic Regression (classification), and Ridge
(regression). Models use bounded local JSON parameters, not arbitrary pickle,
ONNX or PyTorch imports. Native beam-predictor models have a distinct interface
and are not interchangeable with generic models. For paper-specific claims use
the [frozen reference experiments](STUDIO_TEMPLATES.md).

See the [22-template numerical parity audit](STUDIO_TEMPLATE_MIGRATION.md) for original vs migrated results. The original scientific methods are reused; complex internal algorithms may remain atomic batch blocks.
