#!/usr/bin/env bash
# One-command WaveFlow Studio deployment for an existing Ubuntu Apache server.
set -Eeuo pipefail

HOST=jtmk.puo.edu.my
PORT=5056
ADMIN=waveflowadmin
ALLOW_HTTP=0
DRY_RUN=0
APP_DIR=/opt/waveflow
STATE_DIR=/var/lib/waveflow
SERVICE=/etc/systemd/system/waveflow.service
CONF=/etc/apache2/conf-available/waveflow.conf
AUTH=/etc/apache2/waveflow.htpasswd
REPO=https://github.com/nqmn/waveflow.git
REF=feat/studio-guided-wizard
PREFIX=/waveflow
MARKER='# Managed by WaveFlow setup.sh'

usage() {
    cat <<'EOF'
Usage: sudo bash setup.sh [options]

Installs WaveFlow Studio at https://jtmk.puo.edu.my/waveflow/ using Apache
and a loopback-only systemd service. The first install prompts for an Apache
Basic Auth password. Existing credentials and project/state files are preserved.

Options:
  --host HOST       Public hostname for the displayed URL (default jtmk.puo.edu.my)
  --port PORT       Internal loopback port (default 5056; 1024-65535)
  --user USER       Initial Basic Auth username (default waveflowadmin)
  --allow-http      Permit HTTP authentication (trusted network or HTTPS proxy ONLY)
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
        --host|--port|--user)
            (($# >= 2)) || fail "Missing value for $1"
            case "$1" in
                --host) HOST=$2 ;;
                --port) PORT=$2 ;;
                --user) ADMIN=$2 ;;
            esac
            shift 2 ;;
        --allow-http) ALLOW_HTTP=1; shift ;;
        --dry-run) DRY_RUN=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) fail "Unknown option: $1" ;;
    esac
done
[[ "$HOST" =~ ^[A-Za-z0-9][A-Za-z0-9.-]*[A-Za-z0-9]$ && "$HOST" != *..* ]] || fail 'Invalid hostname (no scheme, path or port).'
[[ "$PORT" =~ ^[1-9][0-9]{3,4}$ ]] && (( PORT >= 1024 && PORT <= 65535 )) || fail 'Port must be 1024-65535.'
[[ "$ADMIN" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$ ]] || fail 'Invalid Basic Auth username.'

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
    AuthType Basic
    AuthName "WaveFlow Studio"
    AuthBasicProvider file
    AuthUserFile "$AUTH"
EOF
    if ((ALLOW_HTTP)); then
        printf '    Require valid-user\n'
    else
        cat <<'EOF'
    <RequireAll>
        Require valid-user
        Require expr "%{HTTPS} == 'on'"
    </RequireAll>
EOF
    fi
    printf '</Location>\n'
}

scheme=https
if ((ALLOW_HTTP)); then scheme=http; fi
URL="$scheme://$HOST$PREFIX/"
if ((DRY_RUN)); then
    printf 'Source: %s (%s)\nApplication: %s\nState: %s\nURL: %s\n' "$REPO" "$REF" "$APP_DIR" "$STATE_DIR" "$URL"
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
[[ ! -L "$APP_DIR" && ! -L "$STATE_DIR" && ! -L "$AUTH" ]] || fail 'Refusing symbolic links at managed deployment paths.'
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
if [[ -e "$AUTH" ]]; then
    [[ -f "$APP_DIR/.waveflow-managed" && -f "$AUTH" && $(stat -c %u "$AUTH") == 0 ]] || fail "Refusing to take over existing authentication file $AUTH."
fi
[[ ! -e /var/www/html/waveflow ]] || fail '/var/www/html/waveflow already exists; avoid shadowing that website.'
if [[ -e "$SERVICE" ]]; then cmp -s "$SERVICE" <(render_service) || fail 'Existing WaveFlow service differs; do not change its port in place. See INSTALL.md.'; fi
if [[ -e "$CONF" ]]; then cmp -s "$CONF" <(render_apache) || fail 'Existing Apache config differs; see INSTALL.md before changing it.'; fi
if [[ ! -e "$AUTH" && ! -t 0 ]]; then fail 'First install needs an interactive password prompt; run from an SSH terminal.'; fi

log 'Installing Ubuntu packages (no existing website files are changed)'
if command -v apache2ctl >/dev/null; then apache2ctl configtest; fi
apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y git ca-certificates curl python3 python3-venv python3-pip apache2 apache2-utils libgomp1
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

log 'Configuring authentication and loopback service'
if [[ ! -e "$AUTH" ]]; then
    # Interactive prompt; no password in shell history or the unit file.
    auth_tmp=$(mktemp /etc/apache2/.waveflow-auth.XXXXXX)
    if ! htpasswd -cB "$auth_tmp" "$ADMIN"; then rm -f -- "$auth_tmp"; fail 'Could not create password file.'; fi
    install -o root -g www-data -m 0640 "$auth_tmp" "$AUTH"
    rm -f -- "$auth_tmp"
else
    [[ -f "$AUTH" ]] || fail 'Authentication file is not a regular file.'
    chown root:www-data "$AUTH"
    chmod 0640 "$AUTH"
fi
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

log 'Checking Studio HTML, bundled assets and reference catalog'
"$PYTHON" - "$PORT" "$PREFIX" <<'PY'
import json, sys, time, urllib.request
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse
port, prefix = sys.argv[1:]
base = f'http://127.0.0.1:{port}'
for attempt in range(30):
    try:
        with urllib.request.urlopen(base + '/studio/', timeout=3) as reply:
            html = reply.read().decode()
        break
    except (OSError, ValueError):
        if attempt == 29:
            raise
        time.sleep(1)
class Assets(HTMLParser):
    urls = []
    mount = None
    prefix_meta = None
    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'base':
            self.mount = attrs.get('href')
        elif tag == 'meta' and attrs.get('name') == 'waveflow-url-prefix':
            self.prefix_meta = attrs.get('content')
        elif tag == 'script' and attrs.get('src'):
            self.urls.append(attrs['src'])
        elif tag == 'link' and attrs.get('rel') == 'stylesheet' and attrs.get('href'):
            self.urls.append(attrs['href'])
assets = Assets(); assets.feed(html)
assert 'WaveFlow Studio' in html and len(assets.urls) >= 2, 'Studio page or assets missing'
assert assets.prefix_meta == prefix and assets.mount == prefix + '/static/studio/', 'Studio mount is incorrect'
for url in assets.urls:
    public = urljoin(assets.mount, url)
    assert public.startswith(prefix + '/static/studio/'), f'Asset escapes application prefix: {public}'
    with urllib.request.urlopen(base + urlparse(public).path[len(prefix):], timeout=10) as reply:
        assert reply.status == 200 and reply.read(), f'Asset unavailable: {public}'
with urllib.request.urlopen(base + '/studio/api/templates', timeout=10) as reply:
    catalog = json.load(reply)['templates']
assert len(catalog) >= 17, 'Reference templates missing'
print(f'Studio HTML, {len(assets.urls)} assets and {len(catalog)} reference templates: OK')
PY

log 'Enabling the isolated Apache route and checking configuration'
a2enmod proxy proxy_http alias auth_basic authn_file authz_core authz_user >/dev/null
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
# Reject an unauthenticated public proxy request. HTTP→HTTPS redirects are
# allowed; the administrator must verify authenticated HTTPS from the browser.
code=$(curl --noproxy '*' --max-time 10 -sS -o /dev/null -w '%{http_code}' -H "Host: $HOST" "http://127.0.0.1$PREFIX/studio/")
case "$code" in
    401|403) log "Apache access gate returned $code (unauthenticated)" ;;
    301|302|307|308) log "HTTP vhost redirected ($code); verify the HTTPS URL in your browser" ;;
    *) fail "Unexpected unauthenticated Apache response ($code); check the existing vhost routing." ;;
esac
systemctl enable waveflow.service >/dev/null
installed=1
printf '\nWaveFlow Studio installed successfully.\nURL: %s\nStudio: %s%s\nAuthentication: %s (existing users/passwords retained on rerun)\n' "$URL" "$URL" studio/ "$AUTH"
printf 'Service: systemctl status waveflow\nLogs: journalctl -u waveflow -f\nCheckout: %s\nState: %s\n' "$APP_DIR" "$STATE_DIR"
printf 'Confirm authenticated access via the configured HTTPS vhost. Studio is a shared trusted-user workspace, not a multi-tenant service.\n'
if ((ALLOW_HTTP)); then printf 'WARNING: HTTP Basic Auth is not encrypted; use only behind a trusted HTTPS proxy or on a trusted network.\n'; fi
