#!/usr/bin/env bash
# One-command WaveFlow Studio deployment for an existing Ubuntu Apache server.
set -Eeuo pipefail

HOST=jtmk.puo.edu.my
PORT=5056
ADMIN=""
DRY_RUN=0
APP_DIR=/opt/waveflow
STATE_DIR=/var/lib/waveflow
SERVICE=/etc/systemd/system/waveflow.service
CONF=/etc/apache2/conf-available/waveflow.conf
AUTH_DB="$STATE_DIR/access.sqlite3"
REPO=https://github.com/nqmn/waveflow.git
REF=feat/studio-access-management
PREFIX=/waveflow
MARKER='# Managed by WaveFlow setup.sh'

usage() {
    cat <<'EOF'
Usage: sudo bash setup.sh [options]

Installs WaveFlow Studio at https://jtmk.puo.edu.my/waveflow/ using Apache
and a loopback-only systemd service. The first install prompts for the initial
administrator email and password. WaveFlow itself enforces all access.

Options:
  --host HOST       Public hostname for the displayed URL (default jtmk.puo.edu.my)
  --port PORT       Internal loopback port (default 5056; 1024-65535)
  --admin-email EMAIL  Initial administrator email (prompted if omitted)
  --dry-run         Print deployment plan/configuration without changing anything
  -h, --help        Show this help

Requires Ubuntu 22.04/24.04, systemd, internet access and sudo/root on the server.
Uses existing Apache vhosts/SSL configuration; does not issue TLS certificates.
EOF
}
fail() { printf 'WaveFlow setup: %s\n' "$*" >&2; exit 1; }
log() { printf '\n[WaveFlow] %s\n' "$*"; }
while (($#)); do
    case "$1" in
        --host|--port|--admin-email)
            (($# >= 2)) || fail "Missing value for $1"
            case "$1" in
                --host) HOST=$2 ;;
                --port) PORT=$2 ;;
                --admin-email) ADMIN=$2 ;;
            esac
            shift 2 ;;
        --dry-run) DRY_RUN=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) fail "Unknown option: $1" ;;
    esac
done
[[ "$HOST" =~ ^[A-Za-z0-9][A-Za-z0-9.-]*[A-Za-z0-9]$ && "$HOST" != *..* ]] || fail 'Invalid hostname (no scheme, path or port).'
[[ "$PORT" =~ ^[1-9][0-9]{3,4}$ ]] && (( PORT >= 1024 && PORT <= 65535 )) || fail 'Port must be 1024-65535.'
[[ -z "$ADMIN" || "$ADMIN" =~ ^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z0-9-]+$ ]] || fail 'Invalid administrator email.'

render_service() {
    cat <<EOF
$MARKER
[Unit]
Description=WaveFlow Studio (RIS and wireless simulator)
After=network.target

[Service]
Type=simple
User=waveflow
Group=waveflow
StateDirectory=waveflow
StateDirectoryMode=0750
WorkingDirectory=$STATE_DIR
Environment=HOME=$STATE_DIR
Environment=WAVEFLOW_URL_PREFIX=$PREFIX
Environment=WAVEFLOW_AUTH_DB=$AUTH_DB
Environment=WAVEFLOW_AUTH_SECURE_COOKIE=1
Environment=PYTHONUNBUFFERED=1
Environment=OMP_NUM_THREADS=2
Environment=OPENBLAS_NUM_THREADS=2
Environment=MKL_NUM_THREADS=2
ExecStart=$APP_DIR/.venv/bin/waveflow web --host 127.0.0.1 --port $PORT
Restart=on-failure
RestartSec=3
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
UMask=0077

[Install]
WantedBy=multi-user.target
EOF
}
render_apache() {
    cat <<EOF
$MARKER
# Exact application namespace; no DocumentRoot or existing VirtualHost changes.
RedirectMatch 302 ^${PREFIX}$ ${PREFIX}/
<Location "${PREFIX}/">
    ProxyPass "http://127.0.0.1:${PORT}/" connectiontimeout=5 timeout=600
    ProxyPassReverse "http://127.0.0.1:${PORT}/"
    # HTTPS only; application login and session verification are enforced by WaveFlow.
    Require expr "%{HTTPS} == 'on'"
</Location>
EOF
}

URL="https://$HOST$PREFIX/"
if ((DRY_RUN)); then
    printf 'Source: %s (%s)\nApplication: %s\nState: %s\nURL: %s\nAdministrator: %s\n' "$REPO" "$REF" "$APP_DIR" "$STATE_DIR" "$URL" "${ADMIN:-interactive prompt}"
    printf '\n--- %s ---\n' "$SERVICE"; render_service
    printf '\n--- %s ---\n' "$CONF"; render_apache
    exit 0
fi

[[ $EUID == 0 ]] || fail 'Run as root: sudo bash setup.sh'
[[ -r /etc/os-release ]] || fail 'Cannot identify operating system.'
# shellcheck disable=SC1091
source /etc/os-release
[[ ${ID:-} == ubuntu && ${VERSION_ID:-} =~ ^(22\.04|24\.04)$ ]] || fail 'Use Ubuntu 22.04 or 24.04 LTS.'
[[ -d /run/systemd/system ]] || fail 'A running systemd instance is required (not a build container).'
command -v flock >/dev/null || fail 'flock is required.'
exec 9>/run/lock/waveflow-setup.lock
flock -n 9 || fail 'Another WaveFlow installer is running.'

# Never overwrite another application's files, including symbolic links.
for file in "$SERVICE" "$CONF"; do
    if [[ -e "$file" || -L "$file" ]]; then
        [[ -f "$file" && ! -L "$file" ]] && grep -Fxq "$MARKER" "$file" || fail "Refusing to overwrite $file."
    fi
done
[[ ! -L "$APP_DIR" && ! -L "$STATE_DIR" && ! -L "$AUTH_DB" ]] || fail 'Refusing symbolic links at managed deployment paths.'
if [[ -e "$APP_DIR" ]]; then
    [[ $(stat -c %u "$APP_DIR") == 0 ]] || fail "Existing checkout is not root-owned."
    [[ -d "$APP_DIR/.git" && -f "$APP_DIR/.waveflow-managed" ]] || fail "$APP_DIR already exists and is not managed by this installer."
    [[ $(git -C "$APP_DIR" remote get-url origin) == "$REPO" ]] || fail 'Existing checkout has an unexpected origin.'
    git -C "$APP_DIR" diff --quiet && git -C "$APP_DIR" diff --cached --quiet || fail 'Existing checkout has tracked changes; resolve them before continuing.'
fi
fragment=$(systemctl show --property=FragmentPath --value waveflow.service 2>/dev/null || true)
[[ -z "$fragment" || "$fragment" == "$SERVICE" ]] || fail "Another waveflow.service exists at $fragment."
if [[ -e /etc/apache2/conf-enabled/waveflow.conf || -L /etc/apache2/conf-enabled/waveflow.conf ]]; then
    [[ $(readlink -f /etc/apache2/conf-enabled/waveflow.conf) == "$CONF" && -f "$CONF" ]] || fail 'An unmanaged enabled Apache configuration is named waveflow.conf.'
fi
[[ ! -e /var/www/html/waveflow ]] || fail '/var/www/html/waveflow already exists; avoid shadowing that website.'
if [[ -e "$SERVICE" ]]; then cmp -s "$SERVICE" <(render_service) || fail 'Existing WaveFlow service differs; do not change its port in place. See INSTALL.md.'; fi
if [[ -e "$CONF" ]]; then cmp -s "$CONF" <(render_apache) || fail 'Existing Apache config differs; see INSTALL.md before changing it.'; fi
if [[ ! -e "$AUTH_DB" && ! -t 0 ]]; then fail 'First install needs an interactive password prompt; run from an SSH terminal.'; fi

log 'Installing Ubuntu packages (no existing website files are changed)'
if command -v apache2ctl >/dev/null; then apache2ctl configtest; fi
apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y git ca-certificates curl python3 python3-venv python3-pip apache2 libgomp1
apache2ctl configtest

# Stop on an existing explicitly configured /waveflow namespace. Exclude our file.
for config in /etc/apache2/sites-enabled/* /etc/apache2/conf-enabled/*; do
    [[ -f "$config" ]] || continue
    [[ $(basename "$config") == waveflow.conf ]] && continue
    if grep -Eiq '^[[:space:]]*(ProxyPass(Match)?|Alias(Match)?|Redirect(Match)?|<Location(Match)?)[[:space:]]+"?/?\^?/waveflow([/$"[:space:]>]|$)' "$config"; then
        fail "Potential /waveflow route conflict in $config; resolve before installing."
    fi
done

if ! systemctl is-active --quiet waveflow.service; then
    python3 - "$PORT" <<'PY'
import socket, sys
with socket.socket() as sock:
    try:
        sock.bind(('127.0.0.1', int(sys.argv[1])))
    except OSError as exc:
        raise SystemExit(f'Internal port unavailable: {exc}. Choose --port.')
PY
fi

# Roll back only configuration/service created during this execution. Never
# delete credentials, the checkout, or persistent state on failed installation.
new_service=0
new_conf=0
new_enabled=0
started_service=0
installed=0
stage=''
rollback() {
    local status=$?
    trap - EXIT
    if ((status != 0 && installed == 0)); then
        set +e
        printf '\nSetup failed (exit %s). Restoring only this run\x27s Apache/service changes.\n' "$status" >&2
        if ((new_enabled)); then a2disconf waveflow >/dev/null 2>&1; fi
        if ((new_conf)); then rm -f -- "$CONF"; fi
        if ((new_enabled || new_conf)); then apache2ctl configtest && systemctl reload apache2; fi
        if ((started_service)); then systemctl stop waveflow.service; fi
        if ((new_service)); then
            systemctl disable waveflow.service >/dev/null 2>&1
            rm -f -- "$SERVICE"
            systemctl daemon-reload
        fi
        printf 'Checkout, credentials and state (if created) are preserved. Inspect the error and retry.\n' >&2
    fi
    if [[ -n "$stage" && -d "$stage" ]]; then rm -rf -- "$stage"; fi
    exit "$status"
}
trap rollback EXIT

log 'Preparing the dedicated service account and checkout'
if getent passwd waveflow >/dev/null; then
    IFS=: read -r _ _ _ _ _ account_home account_shell < <(getent passwd waveflow)
    [[ "$account_home" == "$STATE_DIR" && "$account_shell" == */nologin && $(id -gn waveflow) == waveflow ]] || fail 'Existing waveflow account does not match the service account.'
else
    useradd --system --user-group --home-dir "$STATE_DIR" --shell /usr/sbin/nologin waveflow
fi
install -d -o waveflow -g waveflow -m 0750 "$STATE_DIR"
if [[ ! -e "$APP_DIR" ]]; then
    stage=$(mktemp -d /opt/.waveflow-stage.XXXXXX)
    git clone --depth 1 --branch "$REF" "$REPO" "$stage/source"
    touch "$stage/source/.waveflow-managed"
    mv -T -- "$stage/source" "$APP_DIR"
fi
# Source and venv remain root-owned; the service may write only state/temp data.
log 'Installing Python dependencies into an isolated virtual environment'
PYTHON="$APP_DIR/.venv/bin/python"
if systemctl is-active --quiet waveflow.service; then
    [[ -x "$PYTHON" && -x "$APP_DIR/.venv/bin/waveflow" ]] || fail 'Running service has no managed virtual environment; refusing in-place changes.'
    log 'Existing service is running; keeping its installed dependencies unchanged'
else
    python3 -m venv "$APP_DIR/.venv"
    "$PYTHON" -m pip install --upgrade pip setuptools wheel
    "$PYTHON" -m pip install -e "$APP_DIR[web,terminal,plot,optimization]"
fi
"$PYTHON" -m pip check
"$APP_DIR/.venv/bin/waveflow" --help >/dev/null
[[ -f "$APP_DIR/app/static/studio/index.html" ]] || fail 'Studio assets are missing from the checkout.'
log 'Running built-in physics validation'
(cd "$APP_DIR" && runuser -u waveflow -- "$APP_DIR/.venv/bin/waveflow" ui testphysics)

log 'Creating or checking the application access database'
if [[ ! -e "$AUTH_DB" ]]; then
    # Credentials are entered interactively; no password in argv, environment,
    # shell history, source files or systemd configuration.
    bootstrap=(bootstrap --db "$AUTH_DB")
    if [[ -n "$ADMIN" ]]; then bootstrap+=(--email "$ADMIN"); fi
    (cd "$STATE_DIR" && runuser -u waveflow -- "$PYTHON" -m app.auth "${bootstrap[@]}")
fi
(cd "$STATE_DIR" && runuser -u waveflow -- "$PYTHON" -m app.auth check --db "$AUTH_DB")
if [[ ! -e "$SERVICE" ]]; then
    new_service=1
    render_service > "$SERVICE"
    chmod 0644 "$SERVICE"
    systemctl daemon-reload
fi
if ! systemctl is-active --quiet waveflow.service; then
    started_service=1
    systemctl start waveflow.service
fi

log 'Checking login, protected routes and bundled assets'
"$PYTHON" - "$PORT" "$PREFIX" "$APP_DIR" <<'PYHEALTH'
import sys, time, urllib.request, urllib.error
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin
port, prefix, app_dir = sys.argv[1:]
base = f'http://127.0.0.1:{port}'

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

opener = urllib.request.build_opener(NoRedirect)
def check(path, expected):
    try:
        with opener.open(base + path, timeout=5) as reply:
            assert reply.status == expected, (path, reply.status)
            return reply.read().decode(), reply.headers
    except urllib.error.HTTPError as reply:
        assert reply.code == expected, (path, reply.code)
        return reply.read().decode(), reply.headers

for attempt in range(30):
    try:
        login, _ = check('/login', 200)
        break
    except (OSError, ValueError):
        if attempt == 29:
            raise
        time.sleep(1)
assert 'WaveFlow Studio' in login and f'action="{prefix}/login"' in login
for page in ('/studio/', '/classic/'):
    _, headers = check(page, 302)
    assert headers.get('Location') == prefix + '/login', (page, headers)
for api in ('/studio/api/templates', '/api/nodes'):
    check(api, 401)
check('/static/access.css', 200)
check('/static/classic.css', 200)
class Assets(HTMLParser):
    urls = []
    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'script' and attrs.get('src'):
            self.urls.append(attrs['src'])
        elif tag == 'link' and attrs.get('rel') == 'stylesheet' and attrs.get('href'):
            self.urls.append(attrs['href'])
assets = Assets()
assets.feed((Path(app_dir) / 'app/static/studio/index.html').read_text())
assert len(assets.urls) >= 2
for url in assets.urls:
    public = urljoin(prefix + '/static/studio/', url)
    assert public.startswith(prefix + '/static/studio/')
    check(public[len(prefix):], 200)
print(f'Login, authentication gate, {len(assets.urls)} Studio assets: OK')
PYHEALTH

log 'Enabling the isolated Apache route and checking configuration'
a2enmod proxy proxy_http alias authz_core >/dev/null
if [[ ! -e "$CONF" ]]; then
    new_conf=1
    render_apache > "$CONF"
    chmod 0644 "$CONF"
fi
if [[ ! -e /etc/apache2/conf-enabled/waveflow.conf ]]; then
    new_enabled=1
    a2enconf waveflow >/dev/null
fi
apache2ctl configtest
systemctl reload apache2
# Raw HTTP must be blocked or redirected to HTTPS, never serve a login form.
probe=$(curl --noproxy '*' --max-time 10 -sS -o /dev/null -w '%{http_code} %{redirect_url}' -H "Host: $HOST" "http://127.0.0.1$PREFIX/studio/")
code=${probe%% *}
case "$code" in
    403) log 'Apache HTTP access denied as required' ;;
    301|302|307|308) [[ "${probe#* }" == https://* ]] || fail 'HTTP request redirected somewhere other than HTTPS.' ;;
    *) fail "Unexpected HTTP response ($code); ensure the vhost enforces HTTPS." ;;
esac
systemctl enable waveflow.service >/dev/null
installed=1
printf '\nWaveFlow Studio installed successfully.\nURL: %s\nStudio: %s%s\nAuthentication: %s (existing users/passwords retained on rerun)\n' "$URL" "$URL" studio/ "$AUTH_DB"
printf 'Service: systemctl status waveflow\nLogs: journalctl -u waveflow -f\nCheckout: %s\nState: %s\n' "$APP_DIR" "$STATE_DIR"
printf 'Sign in with the administrator email and password, then use Admin access to create user accounts. Confirm HTTPS from the browser. Studio is a shared trusted-user workspace, not a multi-tenant service.\n'
