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
source="Yihong Liu, Feifei Gao and Lei Zhang (2024), DOI 10.1109/LWC.2024.3388273, Fig. 2 and Fig. 4; repository PDF examples/script/content.pdf.",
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

# Nazar et al. (Sensors 2025) source constants; UE coordinates are an explicit
# geometry fixture, not the authors' 1,000 KITTI detections.
NAZAR_SOURCE = "Nazar, A.M.; Selim, M.Y.; Qiao, D. (2025). Sensors 25(1),75. DOI 10.3390/s25010075, equations 1–16, 19–24, Tables 1–2."
NAZAR_URL = "https://doi.org/10.3390/s25010075"
users = [(3,4,0),(6,8,0),(10,2,1),(8,12,2),(12,5,1)]
nodes = [ap((100,100,0),(22,80),freq=5.8),ris(xyz=(0,0,0),xy=(260,80),side=10,normal=0)]
nodes += [node("UE"+str(i+1),"ue",pos,(500+(i%2)*220,35+(i//2)*125),noiseFigureDb=5) for i,pos in enumerate(users)]
nodes += [node("LID1","lidar",(0,0,0),(22,420),range=40,scanRate=10),
          node("FEAT1","features",(0,0,0),(240,420),method="User coordinates"),
          node("ML1","ml",(0,0,0),(460,420),model="Source-derived model"),
          node("CTL1","controller",(0,0,0),(680,420),policy="Joint beamforming")]
edges = [link("AP1","RIS1")] + [link("RIS1","UE"+str(i+1)) for i in range(5)]
edges += [link("LID1","FEAT1","sensor"),link("FEAT1","ML1","ml"),link("ML1","CTL1","control"),link("CTL1","RIS1","control")]
p = project("Nazar LiDAR–RIS channel equations",nodes,edges,
            {"nazarSeed":42,"nazarDownlinkDbm":20,"nazarUplinkDbm":5,"nazarNoiseDbm":-100,"nazarRicianK":10,"nazarPilotLength":15})
write("12-nazar-channel","Nazar 2025 — LiDAR–RIS channel model",
      "Replay source geometry, path loss, Rician channel, unit-modulus phase, orthogonal pilots and hand-computable multi-user SINR.",
      "Published model","nazar-channel",p,[
    check("bs_ris_distance_m","Table 1 BS–RIS distance",math.hypot(100,100),1e-8,"m","√(100² + 100²)"),
    check("bs_ris_pathloss_db","BS–RIS path loss",30+22*math.log10(math.hypot(100,100)),1e-8,"dB","30+22 log10(d)"),
    check("ue1_bs_distance_m","Fixture UE1–BS distance",math.hypot(97,96),1e-8,"m","√(97²+96²)"),
    check("ue1_bs_pathloss_db","Fixture UE1–BS path loss",32.6+36.7*math.log10(math.hypot(97,96)),1e-8,"dB","32.6+36.7 log10(d)"),
    check("ue1_ris_distance_m","Fixture UE1–RIS distance",5,1e-8,"m","√(3²+4²)"),
    check("ue1_ris_pathloss_db","Fixture UE1–RIS path loss",30+22*math.log10(5),1e-8,"dB","30+22 log10(d)"),
    check("rician_los_power_fraction","Rician LOS power fraction",10/11,1e-10,"ratio","K/(K+1)"),
    check("rician_nlos_power_fraction","Rician NLOS power fraction",1/11,1e-10,"ratio","1/(K+1)"),
    check("bs_antennas","Table 1 BS antennas",8,0,"antennas","M=8"),
    check("ris_elements","Table 1 RIS elements",100,0,"elements","N=10×10"),
    check("user_count","Table 1 users",5,0,"users","U=5"),
    check("pilot_length","Table 1 pilot slots",15,0,"slots","L=15"),
    check("pilot_subframes","Pilot subframe count",3,0,"frames","L/U=15/5"),
    check("spacing_factor","Steering phase spacing factor",1,1e-10,"rad","2πd/λ = 1 (Eqs. 3 and 8)"),
    check("pilot_orthogonality_error","Pilot orthogonality residual",0,1e-10,"","DFT pilot Gram residual","max"),
    check("pilot_reconstruction_error","Noiseless pilot reconstruction residual",0,1e-10,"","Despreaded observations minus effective channels","max"),
    check("tiny_sinr_u1","Independent complex fixture SINR (UE1)",0.07960199004975124,1e-10,"ratio","Direct complex projection / (sum stream interference + noise)"),
    check("tiny_sinr_u2","Independent complex fixture SINR (UE2)",43.333333333333336,1e-8,"ratio","Direct complex projection / (sum stream interference + noise)"),
    check("tiny_sum_rate_bps_hz","Independent two-user sum spectral efficiency",math.log2(1+0.07960199004975124)+math.log2(1+43.333333333333336),1e-9,"bit/s/Hz","Σ log2(1+SINR)"),
],["Published BS/RIS geometry and constants; the five UE positions are an illustrative geometry fixture, not KITTI detections.",
   "Path-loss dB is converted to linear amplitude; −100 dB noise interpreted as −100 dBm. Eqs. 13–14 stream indexing interpreted consistently per receiver. Only pilot lengths divisible by U are used for orthogonal subframes.",
   "MRT/channel realization is illustrative; no replication of the paper's trained GNN curves or hardware measurements."],
source=NAZAR_SOURCE,source_url=NAZAR_URL)

p = deepcopy(p); p["name"]="Nazar multi-user GNN experiment"
p["settings"].update(gnn_antennas=8,gnn_elements=100,gnn_pilots=15,gnn_epochs=60,
                     gnn_train_scenes=128,gnn_test_scenes=32,gnn_downlink_dbm=20,gnn_uplink_dbm=5,
                     gnn_noise_dbm=-100,gnn_location_noise_m=.25,gnn_position_jitter_m=12)
p["nodes"][-2]["params"]["model"]="Location-aware GNN + no-location ablation"
# The GNN checks below are invariant/constraint checks, not target paper gains.
# Filled with exact adapter field names after implementation.
NAZAR_GNN_PROJECT = p

# No RIS panel in DeepSense's measured V2I beam prediction reference. The
# graphic is a signal/data workflow, not a claimed measurement-site geometry.
nodes = [ap((0,0,0),(30,80),freq=60),ue((8,8,0),(550,80)),
         node("LID1","lidar",(0,0,0),(30,280),range=40,scanRate=10),
         node("FEAT1","features",(0,0,0),(250,280),method="Measured LiDAR ranges"),
         node("ML1","ml",(0,0,0),(470,280),model="Beam classifier"),
         node("CTL1","controller",(0,0,0),(690,280),policy="64-beam ranking")]
edges=[link("AP1","UE1"),link("LID1","FEAT1","sensor"),link("FEAT1","ML1","ml"),link("ML1","CTL1","control")]
p=project("DeepSense 6G LiDAR measured beam prediction",nodes,edges,
          {"frequencyGHz":60},selection={"ap":"AP1","ris":"","ue":"UE1"})
DEEPSENSE_PROJECT = p
DEEPSENSE_URL="https://www.deepsense6g.net/scenarios/Scenarios%201-9/scenario-8"
DEEPSENSE_SOURCE="Jiang, Charan & Alkhateeb. IEEE WCL, DOI 10.1109/LWC.2022.3219409; DeepSense 6G Scenario 8 and public author reproduction repository."
DEEPSENSE_IMPORT="Download the dataset from its provider and use tools/deepsense_to_waveflow.py to create a bounded JSON file. Attach it through Import dataset. The original paper data and model are not bundled."
write("14-deepsense-lidar","DeepSense 6G — measured-beam prediction",
      "Evaluate a reproducible beam-ranker on user-imported LiDAR scans and measured 64-beam powers with sequence-disjoint splits.",
      "External dataset","deepsense",p,[
    check("dataset_ready","Dataset parsed and evaluated",True,0,"","Valid locally attached scan / measurement pairs"),
    check("evaluated","Evaluation performed",True,0,"","Train / validation / test inference completes"),
    check("group_overlap_count","Capture group overlap",0,0,"groups","Distinct train, validation and test groups"),
    check("oracle_labels_valid","Measured-power oracle labels valid",True,0,"","argmax of complete 64-power vector"),
    check("top5_at_least_top1","Top-5 includes Top-1",True,0,"","Top-5 accuracy ≥ Top-1 accuracy"),
    check("normalized_powers_valid","Normalized selected power bound",True,0,"","0 ≤ selected / optimum ≤ 1"),
],["Dataset is not shipped; no synthetic scores are presented as DeepSense results.",
   "V2I beam prediction, not measured RIS or pedestrian sensing. Original authors' 58.4% Top-1 and 94.9% Top-5 current-beam results are contextual, not pass thresholds for a different model or subset.",
   "User-imported provenance is unverified; the source code license is not permission to redistribute data. No test group may be shared with training or validation."],
source=DEEPSENSE_SOURCE,source_url="https://doi.org/10.1109/LWC.2022.3219409",
dataset_required=True,dataset_schema="waveflow-deepsense-v1",dataset_url=DEEPSENSE_URL,dataset_instructions=DEEPSENSE_IMPORT)

# JRDB: geometry is editable and assumed; the imported sensor coordinate
# transforms establish the actual input positions, not these placeholders.
p=deepcopy(base);p["name"]="JRDB pedestrian observations and simulated steering"
p["nodes"]=[ap((0,5,1.2),(30,80)),ris(xyz=(5,2,1.2),xy=(285,80),normal=90),ue((8,8,1.2),(540,80)),
     node("LID1","lidar",(2,3,1.2),(30,285),range=20,scanRate=10),
     node("FEAT1","features",(0,0,0),(250,285),method="3D cluster features"),
     node("ML1","ml",(0,0,0),(470,285),model="Pedestrian detector"),
     node("CTL1","controller",(0,0,0),(690,285),policy="Fixed-panel phase")]
p["edges"]=[link("AP1","RIS1"),link("RIS1","UE1"),link("LID1","FEAT1","sensor"),link("FEAT1","ML1","ml"),link("ML1","CTL1","control"),link("CTL1","RIS1","control")]
JRDB_PROJECT=p
write("17-jrdb-human","JRDB — human detection and RIS steering",
      "Train and score on user-imported, sequence-disjoint real LiDAR frame annotations; use predicted positions for ideal fixed-panel RIS phase calculations.",
      "External dataset","jrdb-human",p,[
    check("dataset_ready","Dataset parsed and evaluated",True,0,"","Valid labelled pedestrian-frame input"),
    check("sequence_overlap_count","Sequence overlap",0,0,"sequences","Training and test sequence IDs disjoint"),
    check("phase_commands","At least one feasible beam command",1,0,"commands","Fixed-panel front-side and FOV evaluation","min"),
    check("invalid_phase_count","Invalid quantized phase states",0,0,"elements","Each command obeys bit depth"),
    check("phase_error_bounded","Quantization error bounded",True,0,"","Circular error ≤ 180°/2^b"),
    check("max_ideal_focus_error_dB","Ideal focus normalized error",0,1e-8,"dB","|sum(exp(j·0))/N|² = 1","max"),
],["JRDB data requires provider registration and compliance with its terms; no dataset shipped or evaluated here without import.",
   "Detector and RF model are not the official JRDB leaderboard benchmark. Human center is only a proxy for an associated receiver. No physical RF data exists in JRDB.",
   "Real-data origin is declared by the importer, not independently authenticated. Test sequences never train the detector."],
source="Martin-Martin et al., JRDB: A Dataset and Benchmark of Egocentric Robot Visual Perception of Humans in Built Environments.",
source_url="https://arxiv.org/abs/1910.11792",dataset_required=True,dataset_schema="waveflow-jrdb-v1",
dataset_url="https://jrdb.erc.monash.edu/dataset/",
dataset_instructions="Obtain JRDB through the official registered access, convert a bounded labelled sequence subset with tools/jrdb_to_waveflow.py and attach the generated JSON. RF geometry is an editable simulation, not measured site calibration.")

write("13-nazar-gnn","Nazar 2025 — multi-user GNN beamforming",
      "Train a shared mean-message network to optimize multi-user complex precoding and RIS coefficients; compare identical held-out scenes with and without location.",
      "Synthetic research ML","nazar-gnn",NAZAR_GNN_PROJECT,[
    check("antennas","Source BS antenna count",8,0,"antennas","Table 1"),
    check("ris_elements","Source RIS elements",100,0,"elements","Table 1"),
    check("users","Source UE count",5,0,"users","Table 1"),
    check("pilot_slots","Source orthogonal pilot slots",15,0,"slots","Table 1"),
    check("max_power_excess","Downlink power constraint",0,1e-10,"W","Σ ||wᵤ||² ≤ P_d","max"),
    check("max_unit_modulus_error","RIS unit-modulus constraint",0,1e-10,"ratio","|φₙ|=1","max"),
    check("max_precoder_permutation_error","Per-user equivariance residual",0,1e-10,"","Permute inputs; outputs follow same permutation","max"),
    check("max_ris_permutation_error","RIS invariance residual",0,1e-10,"","Permute users; shared phase vector remains invariant","max"),
    check("held_out_fingerprints_differ","Training and held-out inputs differ",True,0,"","Independent spawned RNG streams and fingerprints"),
],["Source-inspired, reduced learned architecture and generated noisy locations; not original SFA3D/KITTI data, weights or 500-epoch training.",
   "Train-only normalization and identical held-out scenes for location vs pilot-only ablation. Actual improvement can be negative; Table 2's aggregate sweeps are contextual, not thresholds.",
   "No exact published LMMSE/no-RIS curve reproduction. Sum-rate optimized; minimum-rate reported separately."],
source=NAZAR_SOURCE,source_url=NAZAR_URL)

nodes=[ap((0,-12,3),(30,80),freq=60),
       ris(xyz=(16,0,4),xy=(285,80),freq=60,side=32,bits=2,normal=180,sigmaReflectionAmplitude=.8),
       ue((0,4,1.5),(540,80)),
       node("Wall1","wall",(-1,-3,0),(760,80),endX=2.8,endY=-3,height=8,attenuationDb=100),
       node("LID1","lidar",(16,0,4),(30,260),range=35,noiseStd=.035),
       node("Radar1","radar",(16,0,4),(30,400),range=60,freqGHz=77),
       node("FEAT1","features",(0,0,0),(270,260),method="Aligned sensors"),
       node("ML1","ml",(0,0,0),(520,260),model="Geometric LiDAR prior"),
       node("CTL1","controller",(0,0,0),(760,260),policy="RIS candidate ranking")]
edges=[link("AP1","RIS1"),link("RIS1","UE1"),link("LID1","FEAT1","sensor"),link("Radar1","FEAT1","sensor"),
       link("FEAT1","ML1","ml"),link("ML1","CTL1","control"),link("CTL1","RIS1","control")]
p=project("SiGMA-inspired synchronized ISAC",nodes,edges,
          {"frequencyGHz":60,"environment":"outdoor","sigmaCodebook":256,"sigmaVelocityX":1.4,
           "sigmaVelocityY":0,"frames":24,"frameInterval":.25,"sigmaAzFov":45,"sigmaElFov":20})
write("16-sigma-isac","SiGMA 2026 — multi-modal ISAC",
      "Synchronized local LiDAR, ideal radar and RF records across moving actor states; fixed RIS codebook, blockage, direct/cascaded channel and normalized gain.",
      "Source-inspired simulation","sigma-isac",p,[
    check("frame_count","Synchronized timeline length",24,0,"frames","24 frames at Δt=0.25 s"),
    check("physical_elements","Source panel elements",1024,0,"elements","32×32"),
    check("codebook_size","Candidate directions",256,0,"beams","16×16 angular grid"),
    check("direct_los_frames","Clear direct-link states",1,0,"frames","At least one LOS state in fixed scene","min"),
    check("direct_nlos_frames","Opaque direct-link states",1,0,"frames","At least one blocked state in fixed scene","min"),
    check("synchronized_frames","Sensor/RF frame alignment",True,0,"","Same frame ID/time and actor state across modalities"),
    check("ng_monotone","Normalized gain non-decreasing with scan budget",True,0,"","max over larger candidate prefix cannot decrease"),
    check("ng_all_ranked","Full ranking normalized gain",1,1e-9,"ratio","max(P)/max(P)"),
    check("max_component_sum_relative_error","Complex cascade consistency",0,1e-9,"ratio","direct + sum of RIS components","max"),
    check("max_coherent_power_relative_error","Coherent power consistency",0,1e-9,"ratio","|h_direct+h_RIS|²","max"),
    check("max_label_oracle_relative_error","Independent label max-power parity",0,1e-9,"ratio","Oracle is exhaustive max over RIS-only candidate powers","max"),
    check("max_matched_phase_relative_error","Matched continuous phase consistency",0,1e-9,"ratio","Constructive phase alignment","max"),
    check("max_normalized_bound_violation","Normalized power bound",0,1e-9,"ratio","0 ≤ normalized gain ≤ 1","max"),
],["Source-derived synchronized-record concept; local parametric scene, not site-grounded CARLA/Sionna ray tracing or imported dataset.",
   "Source codebook sizes and physical panel dimensions adopted; geometry, speed, wall, quantization and effective propagation simplified. Full complex per-element data and power vectors retained in artifacts.",
   "Geometric LiDAR prior is not the paper's camera-assisted learned RIS predictor; published NG/Top-5 results are contextual only, not comparable.",
   "Radar returns are ideal range/Doppler, not actual measured FMCW IQ; no general sensor graph engine."],
source="Bian et al. (2026), SiGMA: Site-Grounded Multi-Modal ISAC Data Generation for Environment-Aware Communications, arXiv:2611.20665, 16 Nov 2026 (preprint); code repository Trans-cending/SiGMA.",
source_url="https://arxiv.org/abs/2611.20665")

p=deepcopy(DEEPSENSE_PROJECT)
p["name"]="Zakeri data-free knowledge distillation"
p["settings"].update(zakeriSeed=42,zakeriEpochs=24,zakeriGeneratorSteps=100,zakeriSyntheticSamples=512)
p["nodes"][-2]["params"]["model"]="CNN-GRU teacher / compact GRU students"
p["nodes"][-1]["params"]["policy"]="Current + future beam ranking"
write("15-zakeri-kd","Zakeri 2026 — data-free knowledge distillation",
      "Train a CNN-GRU teacher, standard and data-free GRU students with MSE/KL, and compare held-out current/future beam prediction.",
      "Synthetic research ML","zakeri-kd",p,[
    check("observation_frames","Observation window",8,0,"frames","L=8"),
    check("future_frames","Prediction horizon",3,0,"frames","V=3"),
    check("codebook_beams","Codebook size",64,0,"beams","M=64"),
    check("teacher_parameters","Teacher parameters",20512,0,"parameters","Sum of dense, convolutional and GRU tensor sizes"),
    check("student_parameters","Student parameters",3068,0,"parameters","Sum of compact GRU tensor sizes"),
    check("parameter_compression_ratio","Parameter ratio",20512/3068,1e-10,"×","Teacher / student parameter count"),
    check("probe_reduction_pct","Five-of-64 scan reduction",100*59/64,1e-10,"%","100(64−5)/64; budget, not measured throughput"),
    check("raw_training_windows_used_by_df_student","Raw windows used by DF student",0,0,"windows","Metadata and teacher only"),
    check("teacher_parameter_changes_after_freeze","Teacher frozen",0,0,"","No teacher parameter change during distillation"),
    check("split_group_overlap","Trajectory group overlap",0,0,"groups","Train / validation / test groups disjoint"),
    check("all_checks_pass","Internal numerical and split checks",True,0,"","See detailed outputs"),
],[ "Reduced independent NumPy method demonstration, not the original DeepSense model or exact published results.",
    "Default synthetic V2I trajectories. Optional local labelled dataset: at least 11 consecutive frames per group, disjoint groups per split; imported provenance unverified.",
    "Data-free describes student training only, not teacher training. Smaller parameter count and scan budget do not imply equal accuracy; compare teacher and students on actual held-out data.",
    "Source current-slot standard KL 57.98% and DF-KD 54.12% are context only; no target accuracy is enforced."],
source="Zakeri et al., Lightweight Data-Free Knowledge Distillation for LiDAR-Aided Beam Tracking in 6G Networks. IEEE TVT (2026); author archive https://oulurepo.oulu.fi/handle/10024/64579.",
source_url="https://doi.org/10.1109/TVT.2026.3707693",dataset_schema="waveflow-deepsense-v1",
dataset_url="https://www.deepsense6g.net/scenarios/Scenarios%201-9/scenario-8",
dataset_instructions="Optional measured Scenario 8 input via converter; use --temporal --max-per-group 15 or more consecutive frames (at least 11). Default runs generated trajectories, not real measurements.")
