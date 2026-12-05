# Studio — universal complex baseband execution

The additive Baseband I/Q domain uses the same typed graph scheduler as native
RF, sensing, ML, temporal and experiment components, but carries actual finite
complex-envelope samples rather than a scalar link budget. The two domains are
not interchangeable. All original 22 reference graphs keep their native
calculation methods and unchanged frozen criteria.

## Quick start

Select **Baseband I/Q · 1-bit RIS** from Reference presets and choose **Run graph**.
The source is split into a direct free-space path and a quantized RIS path.
Both reach the same receiver; their complex samples are summed before noise is
added. The source connects a separate reference wire to the receiver. Expand
the graph artifacts to inspect waveform, spectrum, the equalized constellation,
estimated CSI and numerical evidence. Export I/Q samples and CSI rows as CSV;
graph JSON retains the entire project and trace. The waveform and Hann-window
relative spectrum use up to the first 512 samples for display; exports retain
the complete sample array. The spectral preview uses relative peak dB, not
calibrated power spectral density.

![Coherent 1-bit RIS graph](studio/baseband/01-coherent-ris-schematic.jpg)

![Pilot receiver and constellation](studio/baseband/02-ris-receiver.jpg)

![Complex I/Q and relative spectrum](studio/baseband/03-iq-waveform.jpg)

Select **Baseband I/Q · OFDM chain** for a wired transmitter, gain, complex FIR,
noise and receiver. The full-band pilot OFDM symbol precedes the payload OFDM
symbols. The cyclic prefix is explicit; finite FIR state starts at zero.

![Wired OFDM chain](studio/baseband/06-ofdm-schematic.jpg)

![OFDM pilot CSI and equalized constellation](studio/baseband/07-ofdm-pilot-csi.jpg)

## Typed components

| Block | Inputs → outputs | Editable settings |
| --- | --- | --- |
| I/Q Transmitter | none → iq-out, ref-out | QPSK, 16-QAM, OFDM-QPSK; frequency, sample rate, transmit power, frame/pilot size, subcarriers, CP |
| I/Q Free-space Path | iq-in → iq-out | Receiver ID or name, aligned/rounded integer delay |
| I/Q RIS | iq-in, optional control-in → iq-out | Receiver, square array side 2–16, 1–4 phase bits, spacing in wavelengths, panel normal, amplitude efficiency, state/beam mode, delay |
| I/Q Coherent Combiner | 2–8 iq-in → iq-out | Requires common source frame, carrier, sample rate, length and receiver location |
| I/Q Gain | iq-in → iq-out | Gain in dB (negative is loss) |
| I/Q FIR | iq-in → iq-out | JSON list of 1–64 complex taps, e.g. `[[1,0],[0.2,0]]` |
| I/Q Noise | iq-in → iq-out | Absolute complex noise power, dBm |
| I/Q Receiver | iq-in, ref-in → sensor-out, data-out | Pilot-based CSI and zero-forcing; payload BER/EVM, received power, PAPR; tabular CSI |

The frame schema is `waveflow-iq-v1`: source/frame ID, position, receiver ID
(null before geometry delivery), carrier/sample rate in Hz, waveform and
complex samples in sqrt(mW). JSON exports encode each complex value as
`{"real":number,"imag":number}`. The separate `waveflow-iq-reference-v1`
artifact contains transmitted pilots, normalization, frame layout and payload
bits. It is a simulator scoring reference, not an over-the-air feedback channel.
The receiver estimates CSI from pilot samples only and uses the payload truth
only to evaluate hard decisions and EVM. It never reads a path coefficient
from the propagation block. Every frame/reference match is enforced.

## Model and interpretation

- TX normalization sets mean squared complex-envelope amplitude to
  `10^(powerDbm/10)` mW. QPSK/16-QAM use WaveFlow's native modem; OFDM uses
  IFFT/FFT, a full-band known pilot and CP.
- Direct coefficient: lambda/(4*pi*d) multiplied by exp(-j*2*pi*d/lambda);
  the native XY wall attenuation multiplies amplitude by 10^(-loss_dB/20).
- RIS coefficient: sum of ideal isotropic two-hop Friis field coefficients,
  each with geometric carrier phase and its quantized reflection phase.
  Native centered array and phase quantization primitives are used. The
  vertical panel must face both source and receiver; each hop must be at
  least half a wavelength. Walls use center rays, not per-element ray tracing.
  Efficiency is an amplitude multiplier (not a power fraction). This model
  omits calibrated element patterns, aperture energy constraints, coupling,
  polarization and full-wave effects; it is an idealized comparison model,
  not measured RIS efficiency or a replacement for native LightRIS/SimRIS.
- Four phase modes: **focus** uses receiver geometry (oracle, not a practical
  estimator); **uniform** repeats one state; **states** supplies side² integer
  states in array order; **beam** consumes an explicit absolute-azimuth
  beam command (optional elevation). A connected command is rejected in other
  modes. The array ordering is row-major, horizontal tangent then vertical.
- Aligned delay omits envelope time of flight but retains exact carrier phase.
  Integer delay rounds time of flight to the nearest sample, pads with zeros
  and truncates the frame; RIS uses the center-path delay for every element.
  No circular wrap, fractional-delay filter or blind timing recovery is
  implied. An insufficient CP or unaligned pilot can degrade/fail decoding.
- AWGN has configured mean complex power and independent real/imaginary
  variance of half that power. Its actual sample power is reported separately.
  Seeded local RNG streams are tied to the node and tick, not global RNG.
- Scalar LS CSI for single carrier, per-subcarrier pilot division for OFDM,
  and zero-forcing equalization. Near-zero CSI fails explicitly rather than
  fabricating a decoded result. EVM-derived SNR is a proxy, not independently
  measured noise SNR. BER is a finite simulated bit-error fraction; zero
  errors in one frame does not establish an arbitrarily small true BER.
  CSI table rows from one frame are not independent channel trials.

## Reproducibility and integration

The standard authenticated `graph-run` API and safe terminal action execute
these blocks. Use **Temporal** to move the I/Q Receiver at constant velocity
between ticks, recalculating geometry and pilot CSI. Ticks are independent
finite frames, not correlated fading or continuously synchronized samples.
Use **Experiments** for bounded parameter sweeps, e.g. transmitter power and
`summary.received_power_dbm`, `summary.ber`, or `summary.evm_rms`.
Existing evidence-size, execution-count and graph bounds still apply:
8,192 samples per frame, 48 graph nodes, 24 MB evidence. Use shorter frames
or fewer ticks/cases when needed.

![I/Q receiver motion](studio/baseband/04-receiver-motion.jpg)

![I/Q power sweep and pilot EVM evidence](studio/baseband/05-iq-experiment.jpg)

No serial geometric RIS hops after delivery, independent-source coherent
synchronization, MIMO tensor model, coding, CFO, fractional delay,
frequency-dependent antenna/Touchstone network, SDR streaming, calibration
or hardware/measurement accuracy claim is included.

## Verification

The independent [22-template parity audit](studio/baseband/template-parity.json)
compares the pre-baseband feature tree at d0971031 with the new graph runtime:
all 198 criteria and 2,268 numeric results match exactly (zero absolute and
relative difference), as do 260 other result leaves. Only 15 wall-clock timing
values are excluded. The existing 18 PASS, two paper discrepancies and two
DATA REQUIRED states remain unchanged. This is software parity, not evidence
of newly measured radio accuracy.


The final full regression contains **1,241 passing tests** (two existing
deprecation warnings). The focused suite contains **106 passing tests**, including 34 signal,
67 propagation and five integration cases. Authenticated browser workflows
cover both presets, waveform/spectrum, CSI and CSV exports, motion and the
paired power-to-EVM study. All 22 reference browser runs and the prior Studio
graph, wizard, maturity, access, mount, visual and general regressions passed.
Production assets and a clean wheel were verified.

Run from the repository root:

```bash
python -m pytest tests/test_studio_iq_signal.py tests/test_studio_iq_propagation.py tests/test_studio_baseband.py -q
npm run build --prefix studio
PYTHONPATH=. python tools/studio_baseband_smoke.py --screenshots
```

See [component graph guide](STUDIO_GRAPH.md), [component coverage](STUDIO_COMPONENTS.md)
and [temporal/experiment guide](STUDIO_TEMPORAL_EXPERIMENTS.md).
