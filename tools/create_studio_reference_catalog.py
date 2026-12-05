"""Generate versioned Studio reference projects from fixed source parameters.

This script intentionally does not call WaveFlow simulation to generate expected
values. Values below derive from explicit analytical expressions, predeclared
synthetic-quality bounds, or identified rounded publication tables. Native
regression values, where used, are labelled as such.
"""
from copy import deepcopy
from pathlib import Path
import json
import math

OUT = Path(__file__).resolve().parents[1] / "app" / "reference_templates"
DEFAULT = dict(engine="lightris", seed=42, sweepAlgorithm="coarse-fine", fov=60,
               step=10, pathAlgorithm="dijkstra", environment="indoor", scenario=1,
               frequencyGHz=5.8)
SOURCE = "Independent geometry and numerical model reference; WaveFlow Studio"


def node(name, kind, xyz, xy, **params):
    return dict(id=name, name=name, type=kind, x=xyz[0], y=xyz[1], z=xyz[2],
                dx=xy[0], dy=xy[1], params=params)


def ap(xyz=(0,2,0), xy=(35,120), freq=5.8, bw=20):
    return node("AP1", "ap", xyz, xy, freqGHz=freq, powerDbm=20, bandwidthMHz=bw)


def ris(name="RIS1", xyz=(5,2,0), xy=(285,120), freq=5.8, side=16, bits=2, normal=0, **extra):
    return node(name, "ris", xyz, xy, freqGHz=freq, arraySize=side, bits=bits,
                maxAngle=90, normalAngle=normal, **extra)


def ue(xyz=(8,8,0), xy=(540,120)):
    return node("UE1", "ue", xyz, xy, noiseFigureDb=5)


def link(source, target, domain="rf", source_port=None, target_port=None):
    return dict(id=f"{source}-{target}-{domain}", source=source, target=target,
                sourceHandle=source_port or domain+"-out", targetHandle=target_port or domain+"-in")


def project(name, nodes, edges, settings=None, selection=None):
    return {"version":1, "name":name, "nodes":nodes, "edges":edges,
            "settings":{**DEFAULT, **(settings or {})},
            "selection":selection or {"ap":"AP1","ris":"RIS1","ue":"UE1"}}


def check(field, description, expected, tolerance, unit, formula, op="eq"):
    return {"id":field.replace(".", "-"), "path":"result."+field,
            "description":description, "expected":expected, "tolerance":tolerance,
            "unit":unit, "formula":formula, "operator":op}


def write(id, title, description, kind, action, p, checks, limitations, source=SOURCE, source_url="", **extra):
    OUT.mkdir(parents=True, exist_ok=True)
    payload = dict(id=id, template_version=1, title=title, description=description,
                   kind=kind, action=action, source=source, source_url=source_url,
                   limitations=limitations, project=p, checks=checks, **extra)
    (OUT / (id+".json")).write_text(json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False)+"\n", encoding="utf-8")


base=project("Single-RIS analytical reference", [ap(),ris(),ue()], [link("AP1","RIS1"),link("RIS1","UE1")])
write("01-single-ris", "Single-RIS beamforming", "Native link, quantized phase grid, independent geometry, noise floor and normalized planar array factor.",
      "Analytical", "single-beam", base, [
    check("beam_angle", "RIS-to-UE azimuth", math.degrees(math.atan2(6,3)), 1e-6, "deg", "atan2(8−2, 8−5) × 180/π"),
    check("element_count", "16 × 16 elements", 256, 0, "elements", "16²"),
    check("invalid_phase_count","Invalid 2-bit states",0,0,"elements","All phases belong to {0, 90, 180, 270}°"),
    check("max_phase_error_deg","Maximum circular quantization error",45,1e-7,"deg","180 / 2² (upper bound)","max"),
    check("native_noise_floor_dBm", "Thermal noise + 5 dB NF", -174+10*math.log10(20e6)+5, 1e-5, "dBm", "-174 + 10 log10(20e6) + 5"),
    check("ideal_pattern_at_target_dB","Perfect ideal-array alignment",0,1e-6,"dB","20 log10(|sum(exp(j·0))/256|)"),
], ["Absolute native received power and SNR are model outputs, not measurements.",
    "The normalized planar array-factor diagnostic is separate from the native RIS incident-field phase grid."])

p=deepcopy(base);p["name"]="RIS phase-resolution sweep"
def qloss(bits):
    arg=math.pi/(2**bits*math.sqrt(3))
    return 20*math.log10(0.95*math.sin(arg)/arg)
write("02-phase-quantization", "RIS phase quantization 1–4 bit", "Runs the same native link for all four bit depths; verifies finite phase states and the current loss model.",
      "Analytical","phase-compare",p,[
    *[check(f"loss_{b}bit_dB", f"{b}-bit model loss", qloss(b), 1e-6,"dB", "20 log10[0.95 sin(π/(2^b√3))/(π/(2^b√3))]") for b in range(1,5)],
    check("invalid_phase_count","Total invalid states",0,0,"elements","Each state is an integer multiple of 360/2^b"),
    check("all_phase_errors_bounded","All phase errors bounded",True,0,"","Circular error ≤ 180/2^b"),
],["Loss formula matches the WaveFlow RMS-sinc approximation, not an ideal uniform-distribution coherent gain law.","Bit depth is intentionally swept, overriding the selected RIS bit setting."])

nodes=[ap(),ris(),ris("RIS2",(6,6,0),(285,300)),ris("RIS3",(2,8,0),(285,480)),ue()]
edges=[link(a,b) for n in ["RIS1","RIS2","RIS3"] for a,b in [("AP1",n),(n,"UE1")]]
p=project("Independent three-RIS selection",nodes,edges)
write("03-multi-ris-selection", "Multi-RIS selection", "Ranks three independent candidate links with native WaveFlow LightRIS or SimRIS; not coherent combining.",
      "Native model", "multi-select", p, [
    check("candidate_count","Candidate panels",3,0,"panels","Three separate RIS nodes"),
    check("feasible_count","Finite candidate estimates",3,0,"panels","All three have independent finite model results"),
    check("best_ris","Best panel (native regression fixture)","RIS2",0,"","Frozen rank from the native model, not an independent propagation proof"),
    check("best_beam_angle_deg","Best panel geometric azimuth",45,1e-6,"deg","atan2(8−6, 8−6) × 180/π"),
], ["Model-specific selection ranking, not hardware or independent channel-gain validation.","No simultaneous or serial RIS combination."])

nodes=[ap((0,0,0)),ris("RIS1",(5,3,0),(285,65),side=8,reflectionMagnitude=1),
       ris("RIS2",(5,-3,0),(285,265),side=8,reflectionMagnitude=1),ue((10,0,0))]
edges=[link(a,b) for n in ["RIS1","RIS2"] for a,b in [("AP1",n),(n,"UE1")]]
p=project("Equal-amplitude coherent parallel RIS",nodes,edges)
a=10**(6/20)*64*(299792458/(5.8e9*4*math.pi))**2/34
write("04-cooperative-multi-ris","Cooperative multi-RIS combining","Exact discrete common-panel phase optimization on ideal parallel free-space SISO paths.",
      "Analytical","cooperative",p,[
    check("optimized_gain_over_best_dB","Equal coherent amplitudes",20*math.log10(2),1e-6,"dB","10 log10(|a+a|²/|a|²)"),
    check("incoherent_gain_over_best_dB","Incoherent power sum",10*math.log10(2),1e-6,"dB","10 log10(2|a|²/|a|²)"),
    check("opposed_pair_residual_ratio","Continuous counter-phase null",0,1e-12,"ratio","|a−a|²/|2a|²"),
    check("optimized_normalized_power","Absolute ideal normalized power",(2*a)**2,1e-15,"ratio","|2×10^(6/20)×64×(λ/4π)²/(√34×√34)|²"),
],["Ideal narrowband known coefficients and perfect element focusing; only common panel offsets are quantized.",
   "Not serial multi-hop, real hardware or a full-wave solver."])

# Synthetic point clouds, deterministic seed, disjoint training/calibration/test.
nodes=[ap((0,2,1.2),(30,80)),ris(xyz=(5,2,1.2),xy=(285,80),normal=90),ue((8,8,1.2),(540,80)),
       node("Human1","human",(8,8,0),(540,380),height=1.7,velocityX=1.2,velocityY=0,receiverHeight=1.2),
       node("LID1","lidar",(2,3,1.2),(30,285),range=20,noiseStd=.025,scanRate=10),
       node("FEAT1","features",(0,0,0),(250,285),method="cluster shape"),
       node("ML1","ml",(0,0,0),(470,285),model="deterministic learned model"),
       node("CTL1","controller",(0,0,0),(690,285),policy="adaptive")]
edges=[link("AP1","RIS1"),link("RIS1","UE1"),link("LID1","FEAT1","sensor"),
       link("FEAT1","ML1","ml"),link("ML1","CTL1","control"),link("CTL1","RIS1","control")]
p=project("Synthetic LiDAR human localization",nodes,edges,dict(frames=12,frameInterval=.25,codebookStep=10))
limits=["Synthetic generated clouds, no real LiDAR sensor, occlusion, or physical ray model.",
        "Human target is a proxy for a receiver carried at 1.2 m; inference uses observations, true position used only for labels/evaluation.",
        "Sensor and ML workflow selects named nodes, not a general arbitrary graph execution engine.",
        "Quality criteria are predeclared demonstration bounds, not external experimental ground truth."]
write("05-lidar-human","LiDAR human beamforming","Learned synthetic point-cloud detection and geometric receiver localization drive native RIS beam command.",
      "Synthetic ML","lidar",p,[
    check("detected","Target scene detected",True,0,"","Observed point-cloud classifier"),
    check("scene_localization_error_m","Scene localization error",.25,0,"m","Euclidean estimated vs true centroid error ≤ 0.25m","max"),
    check("angle_error_deg","Beam azimuth error",2,0,"deg","Circular difference commanded vs true azimuth ≤2°","max"),
    check("localization_rmse_m","Held-out localization RMSE",.25,0,"m","RMSE on untouched generated scenes ≤0.25m","max"),
    check("f1_score","Held-out detection F1",.70,0,"ratio","2PR/(P+R) ≥0.70 on synthetic test only","min"),
],limits,source="WaveFlow deterministic synthetic scene generator; seed 42 and disjoint generated splits.")
p=deepcopy(p);p["name"]="Moving human tracking reference"
write("06-dynamic-tracking","Dynamic human beam tracking","Twelve deterministic moving-target frames with observation-based adaptive, static and ideal steering comparison.",
      "Synthetic ML","tracking",p,[
    check("frames","Trajectory frame count",12,0,"frames","12 frames at 0.25 s intervals"),
    check("detected_frames","Detected frame count",10,0,"frames","At least 10 of 12 observed frames","min"),
    check("mean_angle_error_deg","Mean circular angle error",2,0,"deg","Mean circular error ≤ 2°","max"),
    check("mean_localization_error_m","Mean localization error",.25,0,"m","Mean Euclidean error ≤0.25 m","max"),
    check("mean_snr_gain_vs_static_dB","Adaptive versus static gain",0,1e-8,"dB","Adaptive average SNR − static average SNR ≥ 0 for this trajectory","min"),
],limits,source="WaveFlow generated moving human trajectory; seed 42.")
p=deepcopy(p);p["name"]="ML-assisted beam codebook reference"
write("07-ml-beamforming","ML-assisted beamforming","Train reproducible beam prediction from simulated observations; compare with geometry-only and exhaustive native RF on untouched held-out cases.",
      "Synthetic ML","ml-beam",p,[
    check("heldout_beam_cases","Held-out scenes",12,0,"scenes","Independent generated test cases"),
    check("evaluated_beam_cases","Evaluated beam cases",8,0,"scenes","At least 8 of 12 localized cases","min"),
    check("mean_ml_regret_dB","ML SNR regret vs exhaustive",3,0,"dB","Mean(SNR oracle − SNR ML) ≤ 3 dB","max"),
    check("mean_ml_angle_error_deg","ML mean circular beam error",15,0,"deg","Mean circular difference vs true azimuth ≤ 15°","max"),
    check("ml_probes_for_selection","ML selection RF probes",0,0,"probes","Prediction uses point-cloud features only"),
    check("exhaustive_rf_probes_per_case","Exhaustive codebook size",36,0,"probes","360/10 = 36 requested commands, not necessarily distinct physical beams"),
],limits+["Exhaustive is evaluation-only; ML does not need to outperform geometric steering."],
source="WaveFlow deterministic simulated train/calibration/test data, native RF codebook evaluation.")

# From Basar & Yildirim published indoor geometry, deterministic LOS subset.
p=project("SimRIS published-model indoor LOS", [ap((0,25,2),freq=28),
           ris(xyz=(40,50,2),freq=28),ue((38,48,1))],
           [link("AP1","RIS1"),link("RIS1","UE1")],{"engine":"simris","frequencyGHz":28})
def path_gain(d):return -20*math.log10(4*math.pi/(3e8/28e9))-17.3*math.log10(d)
pg1,pg2=path_gain(math.hypot(40,25)),path_gain(3)
g1=10*math.log10(math.pi)
g2=10*math.log10(math.pi*(math.sqrt(8)/3)**.57)
gain=pg1+pg2+g1+g2+20*math.log10(256)
write("08-simris-published","Published SimRIS LOS geometry","Basar et al. indoor geometry; deterministic LOS subset and independently calculated path gains and array scaling.",
      "Published model","simris-reference",p,[
    check("path_gain_ap_ris_dB","TX–RIS LOS path gain",pg1,1e-5,"dB","−20log10(4π/λ) −17.3log10(√(40²+25²))"),
    check("path_gain_ris_ue_dB","RIS–RX LOS path gain",pg2,1e-5,"dB","−20log10(4π/λ) −17.3log10(3)"),
    check("channel_gain_dB","Coherently aligned channel gain",gain,1e-5,"dB","PL₁ + PL₂ + Gₑ(0°) + Gₑ(arcsin(1/3)) + 20log10(256)"),
    check("array_scaling_dB","64→256 elements",20*math.log10(4),1e-6,"dB","20log10(256/64)"),
],["Ideal deterministic LOS subset; no simulated direct path, NLOS, shadowing, hardware effects or SDR measurement.",
   "The paper's complete stochastic curves are not claimed to be reproduced."],
source="Basar, Yildirim & Kilinc (2021), Indoor and Outdoor Physical Channel Modeling and Efficient Positioning for Reconfigurable Intelligent Surfaces in mmWave Bands, DOI 10.1109/TCOMM.2021.3113954.",
source_url="https://doi.org/10.1109/TCOMM.2021.3113954")

p=project("Johari SDR published measurement replay", [ap((0,0,0),freq=5.8,bw=1),
           ris(xyz=(7,0,0),bits=1),ue((7-5/math.sqrt(2),5/math.sqrt(2),0))],
           [link("AP1","RIS1"),link("RIS1","UE1")],
           {"paperEvmOffPct":57.30,"paperEvmOnPct":24.39,"paperRssiOffDbm":-56.82,"paperRssiOnDbm":-43.71})
write("09-johari-2025","Johari 2025 — 5.8 GHz SDR validation","Replay reported SDR EVM/RSSI to verify SNR and BER conventions in the accepted author manuscript, Table 2.",
      "Published measurements","paper",p,[
    check("snr_off_db","SNR without RIS (Table 2)",4.84,.005,"dB","−20log10(0.5730)"),
    check("snr_on_db","SNR with RIS (Table 2)",12.26,.005,"dB","−20log10(0.2439)"),
    check("snr_gain_db","SNR improvement",7.42,.005,"dB","12.25576 − 4.83691"),
    check("rssi_gain_db","RSSI improvement",13.11,.005,"dB","−43.71 − (−56.82)"),
    check("phase_state_count","Binary phase states",2,0,"states","2¹"),
    check("phase_mismatch_count","Binary profile reference mismatches",0,0,"elements","Nearest state via sign(cos(φ))"),
    check("q_function_ber_off","Q-form BER OFF vs Table 2",.00679,.5e-5,"ratio","0.5 erfc(1/EVM RMS)"),
    check("q_function_ber_on","Q-form BER ON vs Table 2",3.35e-9,.5e-11,"ratio","0.5 erfc(1/EVM RMS)"),
    check("ber_off","WaveFlow BER OFF vs Table 2",.00679,.5e-5,"ratio","0.5 erfc(1/(√2 EVM RMS)); printed form mismatch retained"),
    check("ber_on","WaveFlow BER ON vs Table 2",3.35e-9,.5e-11,"ratio","0.5 erfc(1/(√2 EVM RMS)); printed form mismatch retained"),
],["Measured EVM/RSSI are inputs; schematic geometry is illustrative and does not generate the measurements.",
   "Two Table 2 BER checks intentionally reveal the difference between the accepted manuscript's non-equivalent Q and erfc forms. Final publisher PDF not independently inspected.",
   "No CST, RF choke, actual hardware or measured pattern reproduction."],
source="Safpbri Johari et al. (2025), IEEE Access 13, 182556–182568, DOI 10.1109/ACCESS.2025.3624689; author manuscript Section VI-B, Eq. 10 and Table 2",
source_url="https://doi.org/10.1109/ACCESS.2025.3624689")

# The two PDF manuscripts already committed to examples/script.
p=project("Liu 2024 — 256-element ULA", [
    ap((8*math.cos(math.radians(30)),4,0),freq=30),
    ris(xyz=(0,0,0),freq=30,bits=1),ue((-5,5*math.sqrt(3),0))],
    [link("AP1","RIS1"),link("RIS1","UE1")],
    {"frequencyGHz":30,"liuSeed":42})
write("10-liu-2024","Liu 2024 — quantization beams and codebooks",
      "Reproduce analytical and numerical quantization beam angles, Fig. 4 sweep, and map-fusion codebook construction.",
      "Published model","liu2024",p,[
    check("analytic_quant_angle_deg","Fig. 2 analytical quantization lobe",39.829,.002,"deg","Article Fig. 2 analytical angle; printed precision"),
    check("numerical_quant_angle_deg","Fig. 2 numerical quantization lobe",39.833,.01,"deg","Article Fig. 2 simulated angle"),
    check("main_beam_angle_deg","Desired main beam",120,.15,"deg","Article Fig. 2 target"),
    check("max_fig4_error_deg","Fig. 4 maximum analytical/numerical error",.15,0,"deg","Paper reports discrepancy below 0.15°","max"),
    check("binary_phase_state_count","Binary phase-state count",2,0,"states","1-bit phase states"),
    check("specular_beam_angle_deg","Specular direction",150,.15,"deg","180° − 30°"),
    check("specular_strong_peak_count","Specular strong beam count",1,0,"peaks","Single beam at specular angle"),
    check("mf_codeword_count","Map-fusion codeword count",5,0,"codewords","Five target directions in example"),
    check("mf_phase_violation_count","Invalid map-fusion phases",0,0,"elements","Every element remains binary prephased"),
    check("mf_map_mismatch_count","Map-fusion parity mismatches",0,0,"elements","Binary XOR equivalence"),
],["Uses the repository's examples/script/content.pdf.",
   "The schematic tile is a visual proxy only: computation uses a fixed 1×256 ULA, 30 GHz, half-wavelength spacing and angles measured from the array axis. Geometry edits do not change the published ULA model; liuSeed changes the randomized baseline.",
   "Map-fusion improvement is an illustrative seeded numerical result, not reproduction of absolute measured capacity."],
source="Yihong Liu, Xingyu Gao and Jie Zhang (2024), DOI 10.1109/LWC.2024.3388273, Fig. 2 and Fig. 4; repository PDF examples/script/content.pdf.",
source_url="https://doi.org/10.1109/LWC.2024.3388273")

p=project("Vordonis 2025 — AoA beam sweeping",[
    ap((8.5*math.cos(math.radians(-15)),8.5*math.sin(math.radians(-15)),1.3),freq=3.55),
    ris(xyz=(0,0,1.3),freq=3.55,side=32,bits=1,paperSpacingLambda=.5),
    ue((8.5*math.cos(math.radians(30)),8.5*math.sin(math.radians(30)),1.3))],
    [link("AP1","RIS1"),link("RIS1","UE1")],{"frequencyGHz":3.55,"environment":"outdoor","paperEnvironment":"outdoor"})
write("11-vordonis-2025","Vordonis 2025 — AoA field trials",
      "Compare source-derived ideal 1-bit RIS beam-sweep calculations with published outdoor and indoor aggregate field-trial benchmarks.",
      "Published measurements","vordonis2025",p,[
    check("paper_nominal_geometry","Nominal paper geometry",True,0,"","3.55 GHz; 32×32; 8.5 m; −15° incidence; 1.3 m height"),
    check("outdoor_codebook_size","Outdoor codebook directions",13,0,"beams","0°:5°:60°"),
    check("indoor_test_positions","Indoor test positions",4,0,"positions","0°:15°:45°"),
    check("max_continuous_peak_error","Continuous phase alignment error",0,1e-10,"ratio","Normalized |Σ exp(j·0)/N|² = 1"),
    check("max_uniform_closed_form_difference","Uniform array closed-form difference",0,1e-10,"ratio","Independent Dirichlet kernel"),
    check("max_core_array_factor_difference_dB","Native array-factor agreement",0,1e-8,"dB","Production primitive vs source-derived sum"),
    check("adaptive_max_monotone","Greedy maximization monotonic",True,0,"","Every accepted update is non-decreasing"),
    check("adaptive_min_monotone","Greedy minimization monotonic",True,0,"","Every accepted update is non-increasing"),
    check("outdoor_model_max_error_deg","Outdoor maximum AoA error",0,.001,"deg","Reported zero error"),
    check("outdoor_model_min_margin_dB","Outdoor minimum separation vs field trials",5,0,"dB","Reported margin at least 5 dB","min"),
    check("indoor_model_max_error_deg","Indoor offline maximum error vs field trials",10,.001,"deg","Reported maximum 10°"),
    check("indoor_adaptive_max_model_error_deg","Indoor adaptive maximum error",0,.001,"deg","Reported zero error"),
    check("indoor_adaptive_min_model_unresolved_count","Indoor minimization unresolved vs reported mismatches",1,0,"positions","Paper reports one mismatch; ideal ties counted as unresolved, not silently assigned"),
],["Uses the repository's examples/script/content (1).pdf. Ideal far-field, single-polarization array-factor model; assumed half-wavelength pitch, no measured VNA S21, multipath, mutual coupling or calibration.",
   "Outdoor/indoor aggregate checks distinguish mathematical consistency from experiment agreement. Indoor distances and environment in the paper differ; the normalized ideal plane-wave model does not model distance-dependent multipath.",
   "The reported field margin, indoor offline error, and minimization outcome need not agree; differences remain visible."],
source="Vordonis et al. (2025), arXiv:2502.10671v1, equations 3–6, Algorithm 1 and field-trial results; repository PDF examples/script/content (1).pdf.",
source_url="https://arxiv.org/abs/2502.10671")
