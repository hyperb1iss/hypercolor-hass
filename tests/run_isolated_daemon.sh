#!/usr/bin/env bash
# Run on Linux with bubblewrap and Node after 'just e2e-build' in ../hypercolor.
set -euo pipefail
cd "$(dirname "$0")/.."

# Keep uv's temporary environment alive for the entire sandbox.
exec uv run --isolated --frozen bash -eu <<'RUN'
hc=$(cd ../hypercolor && pwd)
python_root=$(python -c 'import sys; print(sys.base_prefix)')
mounts=(--ro-bind /usr /usr)
if [[ "$python_root" != /usr ]]; then
    mounts+=(--ro-bind "$python_root" "$python_root")
fi
for path in /bin /lib /lib64 /etc/{fonts,ssl,passwd,group,localtime}; do
    if [[ -e "$path" ]]; then
        mounts+=(--ro-bind "$path" "$path")
    fi
done
for path in e2e target/debug/{hypercolor,hypercolor-daemon} crates/hypercolor-ui/dist python/src; do
    mounts+=(--ro-bind "$hc/$path" "/repo/$path")
done

# Both processes share a private loopback, ephemeral home, and empty device tree.
exec bwrap --unshare-all --die-with-parent --new-session --clearenv \
    "${mounts[@]}" --dev /dev --proc /proc --tmpfs /tmp --dir /tmp/home --dir /run \
    --ro-bind "$VIRTUAL_ENV" /opt/ha --ro-bind "$(node -p 'process.execPath')" /opt/node \
    --ro-bind "$PWD/custom_components" /repo/hass/custom_components \
    --ro-bind "$PWD/tests" /repo/hass/tests --ro-bind "$PWD/pyproject.toml" /repo/hass/pyproject.toml \
    --setenv PATH /opt:/usr/bin --setenv HOME /tmp/home --setenv LANG C.UTF-8 \
    --setenv PYTHONPATH /repo/hass:/repo/python/src --setenv PYTHONDONTWRITEBYTECODE 1 \
    --chdir /repo/e2e -- /opt/node --input-type=module <<'NODE'
import { spawn } from "node:child_process";
import { once } from "node:events";
import setup from "./harness/global-setup.mjs";
import teardown from "./harness/global-teardown.mjs";
import { readRunState } from "./harness/state.mjs";

await setup();
try {
  const { daemonPort, configPath } = await readRunState();
  const test = spawn("/opt/ha/bin/python", [
    "-m", "pytest", "-o", "cache_dir=/tmp/cache",
    "tests/test_hass_isolated_daemon.py", "tests/test_hass_real_daemon.py",
  ], {
    cwd: "/repo/hass",
    stdio: "inherit",
    env: {
      ...process.env,
      HYPERCOLOR_HASS_ISOLATED_PORT: String(daemonPort),
      HYPERCOLOR_HASS_ISOLATED_CONFIG: configPath,
      HYPERCOLOR_HASS_REAL_E2E: "1",
      HYPERCOLOR_HOST: "127.0.0.1",
      HYPERCOLOR_PORT: String(daemonPort),
    },
  });
  const [code] = await once(test, "exit");
  process.exitCode = code ?? 1;
} finally {
  await teardown();
}
NODE
RUN
