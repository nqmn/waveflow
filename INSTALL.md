# Waveflow Installation Guide

## One-click Ubuntu Server installation (Apache)

For a new Ubuntu 22.04 or 24.04 LTS server with systemd and an existing Apache
HTTPS virtual host, use the installer from the current Studio feature branch.
The bundled frontend only requires Python at deployment; Node.js is needed
only when rebuilding the frontend.

```bash
# Download and inspect the script before running as root.
curl -fsSL https://raw.githubusercontent.com/nqmn/waveflow/feat/studio-access-management/setup.sh -o waveflow-setup.sh
bash waveflow-setup.sh --dry-run
sudo bash waveflow-setup.sh
```

On first installation, enter the initial administrator email and a password
(12–128 characters) interactively. There are no built-in default credentials.
If the administrator email is already known:

```bash
sudo bash setup.sh --host jtmk.puo.edu.my --port 5056 --admin-email admin@your-institution.edu.my
```

Use the actual authorized administrator's email when installing. After setup,
open **https://jtmk.puo.edu.my/waveflow/**, sign in and use **Admin access** to
create ordinary user accounts. No public registration/password reset and no
Apache Basic Auth or unauthenticated web fallback are available.

| Setting | Default |
|---|---|
| Repository branch | `feat/studio-access-management` |
| Read-only application and venv | `/opt/waveflow`, `/opt/waveflow/.venv` |
| Service account | `waveflow` (no interactive login) |
| Persistent state | `/var/lib/waveflow` |
| Private account/session database | `/var/lib/waveflow/access.sqlite3` (0600) |
| systemd service | `waveflow.service` |
| Internal bind | `127.0.0.1:5056` |
| Apache configuration | `/etc/apache2/conf-available/waveflow.conf` |
| Web access | HTTPS only, application session cookie |

Apache strips the `/waveflow` prefix before proxying and rejects raw HTTP
(or the existing vhost redirects to HTTPS). WaveFlow generates all links,
forms, assets and API URLs under `WAVEFLOW_URL_PREFIX=/waveflow`. The service
explicitly configures `WAVEFLOW_AUTH_DB` and Secure cookies. The installer
checks route/port conflicts, application login, protected Studio/Classic
routes and APIs, compiled assets, and Apache configuration. It does not change
DocumentRoot or other vhosts, provision DNS/TLS certificates, or expose a LAN
service port.

The account database stores salted password hashes, revocable server-side
sessions and login-attempt counters, not plaintext passwords. Keep it private,
back it up securely and never commit it to Git. Required authentication
restricts access to trusted users; it does not provide tenant isolation or
separate server-side project storage. The Classic runtime remains shared.

### Verification and operations

```bash
sudo systemctl status waveflow
sudo journalctl -u waveflow -f
sudo apache2ctl configtest
sudo systemctl restart waveflow
```

In the browser, verify the actual HTTPS URL, log in, create a test account,
check that the account cannot open Admin access, run a simulation, reset its
password and confirm the old session is rejected. Only the initial admin is
created at installation; all normal account administration is through Studio.
Reruns retain accounts and state, and refuse unexpected configuration changes.
No privileged installation on a real server is implied by local tests.

If the sole administrator forgets their password, a trusted OS administrator
can perform an interactive, offline maintenance action (no web reset route):

```bash
sudo -u waveflow -- /opt/waveflow/.venv/bin/python -m app.auth reset-admin --db /var/lib/waveflow/access.sqlite3
```

The reset revokes existing admin sessions. Do not expose this command to users
or automation accepting untrusted input.

To detach remote access without deleting accounts or data:

```bash
sudo a2disconf waveflow
sudo apache2ctl configtest && sudo systemctl reload apache2
sudo systemctl disable --now waveflow
```

A failed first installation rolls back only the Apache configuration and service
created during that execution, preserving the checkout, database and state.
Review any new revision and back up `/var/lib/waveflow` before updating a server.
The previous Apache password gate is not an alternate access path.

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
mkdir -p ~/.waveflow && chmod 700 ~/.waveflow
# Bootstrap only once (interactive email and password).
python -m app.auth bootstrap --db ~/.waveflow/access.sqlite3
WAVEFLOW_AUTH_SECURE_COOKIE=0 waveflow web
```

Then open `http://127.0.0.1:5000/studio/`. The old `waveflow --web` launcher continues to work, and the legacy web page is at `http://127.0.0.1:5000/`.

```bash
WAVEFLOW_AUTH_SECURE_COOKIE=0 waveflow web --port 8080
```

Studio requires a bootstrapped private access database even on localhost. See
[required sign-in and administrator access](docs/STUDIO.md#required-sign-in-and-administrator-access).
For local HTTP only, explicitly set `WAVEFLOW_AUTH_SECURE_COOKIE=0` and keep
the default loopback bind; use the HTTPS installer for network deployment.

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
