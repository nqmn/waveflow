"""Non-privileged tests of the Ubuntu deployment plan and input validation."""
from pathlib import Path
import subprocess

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / 'setup.sh'


def invoke(*args):
    return subprocess.run(['bash', str(SCRIPT), *args], capture_output=True, text=True)


def test_shell_syntax_and_help():
    assert subprocess.run(['bash', '-n', str(SCRIPT)]).returncode == 0
    result = invoke('--help')
    assert result.returncode == 0
    assert 'Ubuntu 22.04/24.04' in result.stdout


def test_default_jtmk_dry_run():
    result = invoke('--dry-run')
    assert result.returncode == 0, result.stderr
    output = result.stdout
    assert 'URL: https://jtmk.puo.edu.my/waveflow/' in output
    assert 'Environment=WAVEFLOW_URL_PREFIX=/waveflow' in output
    assert 'web --host 127.0.0.1 --port 5056' in output
    assert 'User=waveflow' in output
    assert 'ProtectSystem=strict' in output
    assert 'WorkingDirectory=/var/lib/waveflow' in output
    assert '<Location "/waveflow/">' in output
    assert 'ProxyPass "http://127.0.0.1:5056/"' in output
    assert 'Environment=WAVEFLOW_AUTH_DB=/var/lib/waveflow/access.sqlite3' in output
    assert 'Environment=WAVEFLOW_AUTH_SECURE_COOKIE=1' in output
    assert 'AuthType Basic' not in output
    assert 'htpasswd' not in output
    assert 'Require expr "%{HTTPS} == \'on\'"' in output
    assert 'RedirectMatch 302 ^/waveflow$ /waveflow/' in output
    assert '\nDocumentRoot' not in output


def test_custom_admin_email_and_port():
    result = invoke('--dry-run', '--host', 'jtmk.local', '--port', '5510',
                    '--admin-email', 'admin@example.test')
    assert result.returncode == 0, result.stderr
    output = result.stdout
    assert 'URL: https://jtmk.local/waveflow/' in output
    assert 'Administrator: admin@example.test' in output
    assert 'web --host 127.0.0.1 --port 5510' in output
    assert 'ProxyPass "http://127.0.0.1:5510/"' in output
    assert 'Require expr' in output


@pytest.mark.parametrize('args', [('--port','65536'), ('--port','80'),
                                   ('--port','1;id'), ('--host','https://example.org'),
                                   ('--host','example.org/elsewhere'), ('--admin-email','bad:name'), ('--allow-http',), ('--user','legacy'),
                                   ('--port',), ('--unknown',)])
def test_invalid_inputs_fail_before_deployment(args):
    result = invoke('--dry-run', *args)
    assert result.returncode != 0
    assert 'WaveFlow setup:' in result.stderr
    assert 'ProxyPass' not in result.stdout
