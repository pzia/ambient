#!/bin/bash
set -eu
export HOME=$(mktemp -d)
export XDG_DATA_HOME=$HOME/data XDG_CONFIG_HOME=$HOME/config
deploy/install.sh --no-services
export PATH="$HOME/.local/bin:$PATH"
ambient version
ambient doctor --json
ambient backup "$HOME/manual.zip"
XDG_DATA_HOME=$HOME/restored ambient restore "$HOME/manual.zip"
XDG_DATA_HOME=$HOME/restored ambient doctor --deep

# #107 : les unit files installés durcissent fichiers, réseau et noyau.
for unit in ambient-api ambient-core; do
  service="$XDG_CONFIG_HOME/systemd/user/$unit.service"
  test -f "$service"
  for directive in NoNewPrivileges PrivateTmp ProtectSystem=full \
    ProtectKernelTunables ProtectKernelModules ProtectKernelLogs \
    ProtectControlGroups RestrictSUIDSGID LockPersonality \
    RestrictNamespaces RestrictAddressFamilies; do
    grep -q "$directive" "$service"
  done
  grep -q "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6" "$service"
done

# Interrupt real installation at dependency setup, publication and activation.
mkdir "$HOME/shims"
export REAL_UV=$(command -v uv)
cat >"$HOME/shims/uv" <<'SH'
#!/bin/bash
if [[ $FAIL == uv ]]; then exit 75; fi
exec "$REAL_UV" "$@"
SH
for cmd in ln systemctl; do
cat >"$HOME/shims/$cmd" <<'SH'
#!/bin/bash
if [[ $0 == */systemctl ]]; then
  [[ $FAIL != "$2" ]]
  exit
fi
if [[ $FAIL == launcher && $1 == -sfn ]] || [[ $FAIL == unit && $2 == */ambient-core.service ]]; then exit 75; fi
exec /usr/bin/ln "$@"
SH
done
chmod +x "$HOME"/shims/*
export PATH="$HOME/shims:$PATH"
export XDG_DATA_HOME=$HOME/retry XDG_CONFIG_HOME=$HOME/retry-conf
unlink "$HOME/.local/bin/ambient"
for fault in uv launcher unit daemon-reload enable; do
 if FAIL=$fault deploy/install.sh; then exit 1; fi
 test -f "$XDG_DATA_HOME/ambient/.installing"
done
FAIL=none deploy/install.sh
test ! -e "$XDG_DATA_HOME/ambient/.installing"
ambient version

# Same schema as alpha.1 with the old launcher, fake systemd and status endpoint.
export FAIL=none
PYTHONPATH=. "$XDG_DATA_HOME/ambient/current/.venv/bin/python" -s -P - <<'PY'
from pathlib import Path
from unittest.mock import patch
from ambient.store import root
from deploy import from_source
old = (root()/"current").resolve()
(old/"pyproject.toml").write_text('[project]\nversion="2.0.0a1"\n')
marker = root()/"models/keep"
marker.write_text("model")
token = (root()/"hot/token").read_bytes()
available=patch.object(from_source.shutil, "disk_usage").start()
available.return_value.free=2_000_000_000
with patch.object(from_source.update, "system") as system:
    with patch.object(from_source, "check_api", side_effect=RuntimeError("test rollback")):
        try:
            from_source.deploy(Path.home()/"failed.zip")
        except RuntimeError as err:
            assert str(err) == "test rollback"
        else:
            raise AssertionError("Rollback attendu")
    assert (root()/"current").resolve() == old
    assert (Path.home()/"failed.zip").is_file()
    assert not (root()/".update-pending").exists()
    with patch.object(from_source, "check_api"):
        from_source.deploy(Path.home()/"success.zip")
    assert (root()/"current").resolve() != old
    assert (root()/"current/ambient/__main__.py").is_file()
    assert system.called and old.exists()
    assert marker.read_text() == "model" and token == (root()/"hot/token").read_bytes()
PY
