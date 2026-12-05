# Waveflow Installation Guide

## One-click Ubuntu Server installation (Apache)

For Ubuntu 22.04 or 24.04 LTS with systemd, use the server installer from the
current Studio feature branch. It installs the bundled Studio, CLI, RF engines,
reference catalog, scikit-learn predictor and dataset/CSI workflows in a Python
virtual environment; Node.js is not required.

```bash
# Download the installer; inspect or dry-run it before executing as root.
curl -fsSL https://raw.githubusercontent.com/nqmn/waveflow/feat/studio-guided-wizard/setup.sh -o waveflow-setup.sh
bash waveflow-setup.sh --dry-run
sudo bash waveflow-setup.sh
```

If already in a checkout containing the installer, just run `sudo bash setup.sh`.
On first installation enter a password for the default `waveflowadmin` account.
The default public URL is **https://jtmk.puo.edu.my/waveflow/** (redirects to
`/waveflow/studio/`); the Classic UI is at `/waveflow/classic/`.

| Setting | Default |
|---|---|
| Repository branch | `feat/studio-guided-wizard` |
| Read-only application and virtual environment | `/opt/waveflow`, `/opt/waveflow/.venv` |
| Service/state user | `waveflow` (no interactive login) |
| Persistent service state | `/var/lib/waveflow` |
| systemd service | `waveflow.service` |
| Internal bind | `127.0.0.1:5056` |
| Apache configuration | `/etc/apache2/conf-available/waveflow.conf` |
| Password file | `/etc/apache2/waveflow.htpasswd` |

Apache strips the `/waveflow` prefix before proxying; the service sets
`WAVEFLOW_URL_PREFIX=/waveflow` so the generated HTML, frontend assets and APIs
remain inside that path. The installer enables only the necessary modules and
its own path-specific configuration (inherited by Apache virtual hosts), checks
potential route/port conflicts, validates the Apache configuration before
reloading it, runs the built-in physics suite, and checks Studio assets and the
reference API. It does not overwrite DocumentRoot, existing vhost files, or
unmanaged configuration. The application process is not exposed on a LAN port.

Existing DNS, HTTPS certificate and HTTPS-enabled vhost are prerequisites for
remote HTTPS access; the installer does not replace or provision them. The
Apache password gate restricts access but **does not make Studio a multi-tenant
service**: the original Classic runtime/state is shared. Offer access only to
trusted researchers or staff; do not use this as anonymous public hosting.

Custom hostname/port or an explicit initial username:

```bash
sudo bash setup.sh --host jtmk.puo.edu.my --port 5056 --user waveflowadmin
```

If Apache receives HTTP only from a trusted HTTPS-terminating reverse proxy
(e.g. a privately configured tunnel), use `--allow-http` explicitly. Basic Auth
is not encrypted over raw HTTP; do not use that option on an untrusted network.
The default profile contains the Studio scikit-learn ML predictor; native
PyTorch/CV pipelines, MATLAB, GPU support and external measured datasets are
optional, not silently installed.

### Verification and operations

```bash
sudo systemctl status waveflow
sudo journalctl -u waveflow -f
sudo systemctl restart waveflow
sudo apache2ctl configtest
# Add/change an authorized Apache Basic Auth user (interactive password):
sudo htpasswd -B /etc/apache2/waveflow.htpasswd waveflowadmin
```

Check the authenticated HTTPS URL in your browser, create a wizard project and
run a reference experiment. The installer checks the local backend and the
unauthenticated Apache route (401/403 or existing HTTPS redirect); it cannot
prove that public DNS, certificate, or client authentication works from a
remote network. Existing credentials, state and checked-out revision are
preserved on rerun; this is not an unattended upgrade command. Review a new
revision and back up `/var/lib/waveflow` before upgrading manually.

To remove remote access without deleting projects or credentials:

```bash
sudo a2disconf waveflow
sudo apache2ctl configtest && sudo systemctl reload apache2
sudo systemctl disable --now waveflow
```

On a failed first installation, the script automatically removes only the
Apache configuration and unit created during that run, retaining the checkout,
passwords and state for diagnosis/retry. Ubuntu packages and enabled Apache
modules are intentionally not removed, since other sites may use them.

## Requirements

- Python 3.7 or later
- pip
- Git (for source install)

## Option A — Install from PyPI

The fastest way to get started:

```bash
pip install waveflow-sim
```

Includes: physics models, beam sweeping, pathfinding, CLI, and Python API.  
Excludes: terminal UI, web interface, ML predictors, plots, computer vision.

## Option B — Install from Source (Recommended for Development)

```bash
git clone https://github.com/nqmn/waveflow
cd waveflow
pip install -e .
```

Editable mode (`-e`) means changes to source files take effect immediately without reinstalling.

## Virtual Environment (Recommended)

Isolates Waveflow from your system Python:

```bash
python3 -m venv .venv
source .venv/bin/activate      # Linux / macOS
.venv\Scripts\activate         # Windows

pip install -e .
```

## Optional Extras

Install additional capabilities as needed:

| Extra | Command | Adds |
|---|---|---|
| Terminal UI | `pip install -e ".[terminal]"` | `waveflow ui` commands (Typer + Rich) |
| Plots | `pip install -e ".[plot]"` | `plot` command, charts (Matplotlib) |
| ML predictors | `pip install -e ".[ml]"` | ML beam angle predictors (scikit-learn + PyTorch) |
| Vision | `pip install -e ".[vision]"` | ArUco / HOG sweep modes (OpenCV) |
| Web interface | `pip install -e ".[web]"` | `waveflow web` (Flask, Waitress, scikit-rf and bundled Studio frontend) |
| Optimization | `pip install -e ".[optimization]"` | Phase optimization (CVXPY + SCS) |
| Development | `pip install -e ".[dev]"` | pytest, black, flake8, mypy, matplotlib |
| Everything | `pip install -e ".[all]"` | All of the above |

Most users only need core + terminal:

```bash
pip install -e ".[terminal]"
```

## WaveFlow Studio GUI

From the v2.1 source checkout, install the optional web dependencies:

```bash
pip install -e ".[web]"
waveflow web
```

Then open `http://127.0.0.1:5000/studio/`. The old `waveflow --web` launcher continues to work, and the legacy web page is at `http://127.0.0.1:5000/`.

```bash
waveflow web --port 8080
```

Studio is intended for local, trusted research use (the server binds to loopback by default). Do not expose it publicly without an appropriate authentication and deployment layer.

Bundled production assets are included so Node.js is not required to run Studio. For frontend development, use:

```bash
cd studio
npm ci
npm run build
```

See **[Studio user guide](docs/STUDIO.md)** for an illustrated walkthrough and the supported console command subset.

## Verify the Installation

Run this after installing to confirm everything works:

```bash
# 1. Check the CLI entry point
waveflow --help
```

```
usage: waveflow [-h] [--web] [--cli] [--terminal] ...
Waveflow v2.1 Advanced Wireless and RIS Simulator
```

```bash
# 2. Quick simulation check
python3 - <<'PY'
from core import RISNetwork
net = RISNetwork(enable_messaging=False)
net.add_ap('ap1', 0, 2)
net.add_ris('ris1', 5, 2, max_angle_deg=90)
net.add_ue('ue1', 10, 5)
result = net.connect('ap1', 'ris1', 'ue1', use_get_snr=False)
print('OK — snr_dB:', round(result['snr_dB'], 2))
PY
```

```
OK — snr_dB: 29.9
```

```bash
# 3. Run the physics validation suite
waveflow ui testphysics

# 4. Run the compile check
python3 -m compileall core controller cli risnet waveflow config utils
```

## Running Tests

```bash
# After pip install -e ".[dev]"
pytest tests/ -v

# Without pytest (fallback)
PYTHONPATH=. python3 tests/test_physics_fixes.py
PYTHONPATH=. python3 tests/test_smoke.py
```

Known: `tests/test_fixes.py` TEST 3 (RMS Phase Error with Angle Wrapping) has
a stale expected value and will report one failure. All other tests pass.

## Troubleshooting

**`ModuleNotFoundError: No module named 'core'`**

Run scripts from the repository root, or set `PYTHONPATH`:

```bash
cd /path/to/waveflow
PYTHONPATH=. python3 your_script.py
```

Or install in editable mode: `pip install -e .`

**`externally-managed-environment` error from pip**

Your system Python is protected. Use a virtual environment:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
```

**`waveflow` command not found after install**

```bash
pip install -e .
which waveflow    # Linux/macOS
where waveflow    # Windows
```

The legacy `risnet` command is also installed for backward compatibility.

**`ValueError: AP outside RIS FOV`**

The RIS has a default ±60° field of view. Place the AP and UE within the RIS
boresight range, or widen the FOV:

```python
net.add_ris('ris1', 5, 0, max_angle_deg=90)  # ±90° FOV
```

**ML predictor not found**

ML predictors require pre-trained model files in
`controller/beamsweeping/ml/models/`. Generate a dataset and train models first:

```bash
PYTHONPATH=. python3 controller/beamsweeping/ml/tools/dataset_builder.py
PYTHONPATH=. python3 controller/beamsweeping/ml/tools/train_rf.py
```

**MATLAB integration errors**

MATLAB integration is optional and lazy-loaded. If MATLAB is not installed,
`MatlabBridge` will fail gracefully and all non-MATLAB functionality remains
available.
