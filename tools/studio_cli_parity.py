"""Run one AP–RIS–UE topology via Studio HTTP and the actual WaveFlow CLI."""
import argparse
import json
import math
import os
from pathlib import Path
import subprocess
import sys

from app import create_app

METRICS = ("snr_dB", "pwr_dBm", "beam_angle")
ABS_TOL = 1e-8
SEED = 42
BEAM_DEG = 40


def inputs(engine):
    pairs = [
        ("AP1", "ap", "AccessPoint", [0, 2, 0],
         {"freqGHz": 5.8, "powerDbm": 20, "bandwidthMHz": 20, "antennaGainDb": 3, "noiseFigureDb": 6},
         {"freq": 5.8e9, "power_dBm": 20, "bandwidth_MHz": 20,
          "antenna_gain_dBi": 3, "noise_figure_dB": 6}),
        ("RIS1", "ris", "RIS", [5, 2, 0],
         {"freqGHz": 5.8, "arraySize": 8, "bits": 2, "maxAngle": 90, "normalAngle": 0},
         {"freq": 5.8e9, "N": 8, "bits": 2, "max_angle_deg": 90, "normal_angle_deg": 0}),
        ("UE1", "ue", "UE", [8, 8, 0],
         {"antennaGainDb": 3, "noiseFigureDb": 6}, {"antenna_gain_dBi": 3, "noise_figure_dB": 6}),
    ]
    studio = {"version": 1, "name": f"CLI parity {engine}",
              "nodes": [{"id": name, "name": name, "type": short, "x": pos[0], "y": pos[1], "z": pos[2],
                         "params": gui} for name, short, _, pos, gui, _ in pairs],
              "edges": [], "settings": {"engine": engine, "seed": SEED, "beamAngle": BEAM_DEG, "environment": "indoor", "scenario": 1},
              "selection": {"ap": "AP1", "ris": "RIS1", "ue": "UE1"}}
    return studio, {"nodes": [{"name": name, "type": kind, "pos": pos, **cli}
                               for name, _, kind, pos, _, cli in pairs]}


def write(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def run_case(client, output, engine):
    studio, topology = inputs(engine)
    cli_input = output / f"{engine}-topology.json"
    cli_result = output / f"{engine}-cli.json"
    write(cli_input, topology)
    write(output / f"{engine}.waveflow.json", studio)
    cli_result.unlink(missing_ok=True)
    command = (f"connect AP1 RIS1 UE1 --channel-model {engine} --environment indoor "
               f"--scenario 1 --beam {BEAM_DEG} --seed {SEED} --no-feedback --no-waveform")
    run = subprocess.run([sys.executable, "-m", "waveflow", "ui", "shell",
                          "--topology", cli_input.name],
                         input=f"{command}\nsave {cli_result.name}\nquit\n", cwd=output,
                         text=True, capture_output=True, encoding="utf-8",
                         env={**os.environ, "NO_COLOR": "1"}, timeout=90, check=True)
    (output / f"{engine}-cli.log").write_text(run.stdout + run.stderr, encoding="utf-8")
    record = json.loads(cli_result.read_text(encoding="utf-8"))["results"]["connect"]
    params = record["parameters"]
    if params["seed"] != SEED or params["requested_angle_deg"] != BEAM_DEG or params["enable_feedback"] or params["use_waveform"]:
        raise RuntimeError(f"CLI execution did not use planned parameters: {params}")
    response = client.post("/studio/api/run", json={**studio, "action": "connect"})
    if response.status_code != 200:
        raise RuntimeError(response.get_data(as_text=True))
    api = response.get_json()
    write(output / f"{engine}-studio.json", api)
    a, b = api["result"], record["metrics"]
    comparisons = {k: {"studio": a[k], "cli": b[k], "abs_delta": abs(a[k] - b[k]),
                       "pass": math.isclose(a[k], b[k], rel_tol=0, abs_tol=ABS_TOL)}
                   for k in METRICS}
    matched_engine = all(x["channel_model_used"] == x["channel_model_requested"] == engine
                         and not x.get("channel_model_fallback_reason") for x in (a, b))
    return {"engine": engine, "engine_match_no_fallback": matched_engine, "metrics": comparisons,
            "pass": matched_engine and all(c["pass"] for c in comparisons.values())}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    output = args.out.resolve()
    output.mkdir(parents=True, exist_ok=True)
    with create_app().test_client() as client:
        cases = [run_case(client, output, engine) for engine in ("lightris",)]
    summary = {"scope": "software parity only; no RF hardware", "seed": SEED,
               "absolute_tolerance_dB_dBm_deg": ABS_TOL, "cases": cases}
    write(output / "summary.json", summary)
    print(json.dumps(summary, indent=2))
    return 0 if all(c["pass"] for c in cases) else 1


if __name__ == "__main__":
    raise SystemExit(main())
