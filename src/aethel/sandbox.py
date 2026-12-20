from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

from aethel.evolution import SandboxTestResult, SandboxUnavailable


class WslNamespaceSandboxRunner:
    """Run the stable test suite in a WSL2 user/mount/PID/network namespace.

    The test process sees a bounded tmpfs root with a read-only copied runtime/source,
    all Linux capabilities dropped, a private network namespace with loopback only,
    and no Windows or home mounts.
    This is a stronger boundary than a Python virtual environment, but shares the
    WSL2 kernel and is not a hypervisor or a defense against kernel vulnerabilities.
    """

    _ATTESTATION = "AETHEL_SANDBOX_ATTESTATION="
    _RESULT = "AETHEL_TEST_RESULT="
    _COPY_RUNTIME = r"""
import os, pathlib, re, shutil, subprocess, sys
root = pathlib.Path(sys.argv[1])
for directory in ('usr/bin', 'usr/lib', 'lib', 'lib64'):
    (root / directory).mkdir(parents=True, exist_ok=True)
shutil.copytree('/usr/lib/python3.12', root / 'usr/lib/python3.12', symlinks=True)
shutil.copy2('/usr/bin/python3.12', root / 'usr/bin/python3.12')
(root / 'usr/bin/python3').symlink_to('python3.12')
for binary in ('/usr/bin/unshare', '/usr/bin/mount', '/usr/bin/setpriv'):
    destination = root / binary.lstrip('/')
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(binary, destination)
dependencies = set()
targets = [pathlib.Path('/usr/bin/python3.12'), pathlib.Path('/usr/bin/unshare'),
           pathlib.Path('/usr/bin/mount'), pathlib.Path('/usr/bin/setpriv')]
targets.extend(pathlib.Path('/usr/lib/python3.12/lib-dynload').glob('*.so'))
for target in targets:
    result = subprocess.run(['ldd', str(target)], capture_output=True, text=True, check=False)
    for line in result.stdout.splitlines():
        match = re.search(r'=>\s+(/[^\s]+)', line) or re.match(r'\s+(/[^\s]+)\s+\(', line)
        if match:
            dependency = pathlib.Path(match.group(1))
            if dependency.exists():
                dependencies.add(dependency)
                if dependency.is_symlink():
                    link = pathlib.Path(os.readlink(dependency))
                    dependencies.add(link if link.is_absolute() else dependency.parent / link)
                dependencies.add(dependency.resolve())
for dependency in dependencies:
    destination = root / dependency.relative_to('/')
    destination.parent.mkdir(parents=True, exist_ok=True)
    if dependency.is_symlink():
        destination.symlink_to(os.readlink(dependency))
    elif dependency.is_file() and not destination.exists():
        shutil.copy2(dependency, destination)
"""
    _COPY_SOURCE = r"""
import pathlib, shutil, sys
source = pathlib.Path(sys.argv[1]).resolve()
base = pathlib.Path(sys.argv[2])
if base.parent != pathlib.Path('/tmp') or not base.name.startswith('aethel-sbox-') or base.exists():
    raise SystemExit('refusing an unsafe WSL staging path')
project = source / 'project'
if not project.is_dir() or not (project / 'src').is_dir() or not (project / 'tests').is_dir():
    raise SystemExit('staged project is incomplete')
for name in ('src', 'tests'):
    tree = project / name
    if any(item.is_symlink() for item in tree.rglob('*')):
        raise SystemExit('symbolic links are not allowed in the sandbox input')
base.mkdir(mode=0o700, parents=False, exist_ok=False)
(base / 'input').mkdir(mode=0o700)
(base / 'input' / 'project').mkdir(mode=0o700)
shutil.copytree(project / 'src', base / 'input' / 'project' / 'src')
shutil.copytree(project / 'tests', base / 'input' / 'project' / 'tests')
shutil.copyfile(source / 'runner.py', base / 'input' / 'runner.py')
shutil.copyfile(source / 'probe.py', base / 'input' / 'probe.py')
shutil.copyfile(source / 'isolation.sh', base / 'input' / 'isolation.sh')
shutil.copyfile(source / 'copy_runtime.py', base / 'input' / 'copy_runtime.py')
(base / 'root').mkdir(mode=0o700)
"""
    _PROBE = r"""
import json, os, pathlib, subprocess, sys
import resource
failures = []
resource.setrlimit(resource.RLIMIT_NPROC, (128, 128))
if os.geteuid() != 0:
    failures.append('sandbox_uid_not_mapped_root')
status = {}
for line in pathlib.Path('/proc/self/status').read_text(encoding='ascii').splitlines():
    if ':' in line:
        key, value = line.split(':', 1)
        status[key] = value.strip()
for key in ('CapEff', 'CapPrm', 'CapBnd', 'CapAmb'):
    if status.get(key) != '0000000000000000':
        failures.append('capability_not_dropped_' + key)
if status.get('NoNewPrivs') != '1':
    failures.append('no_new_privs_missing')
uid_map = pathlib.Path('/proc/self/uid_map').read_text(encoding='ascii').split()
if len(uid_map) != 3 or uid_map[0] != '0' or uid_map[2] != '1':
    failures.append('user_namespace_mapping_not_single_uid')
if not os.path.ismount('/') or not os.path.ismount('/tmp'):
    failures.append('bounded_tmpfs_root_or_scratch_missing')
if os.path.exists('/mnt') or os.path.exists('/home') or os.path.exists('/root'):
    failures.append('host_paths_visible')
routes = pathlib.Path('/proc/net/route').read_text(encoding='ascii')
if any(line.split()[1] == '00000000' for line in routes.splitlines()[1:] if len(line.split()) > 1):
    failures.append('default_network_route_present')
interfaces = [line.split(':', 1)[0].strip() for line in pathlib.Path('/proc/net/dev').read_text().splitlines()[2:]]
if interfaces != ['lo']:
    failures.append('unexpected_network_interface')
try:
    pathlib.Path('/work/project/.sandbox-write-check').write_text('no', encoding='ascii')
    failures.append('source_mount_writable')
except OSError:
    pass
try:
    pathlib.Path('/.sandbox-write-check').write_text('no', encoding='ascii')
    failures.append('sandbox_root_writable')
except OSError:
    pass
pathlib.Path('/tmp/aethel-sandbox-write-check').write_text('ok', encoding='ascii')
pathlib.Path('/tmp/aethel-sandbox-write-check').unlink()
remount = subprocess.run(['/usr/bin/mount', '-o', 'remount,rw', '/'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
if remount.returncode == 0:
    failures.append('nested_user_namespace_can_remount_root')
summary = {'tests_run': 0, 'failures': len(failures), 'errors': 0, 'skipped': 0,
           'probe_failures': failures, 'system_mount_remount_exit': remount.returncode}
print('AETHEL_TEST_RESULT=' + json.dumps(summary, separators=(',', ':')), flush=True)
sys.exit(1 if failures else 0)
"""
    _TEST_RUNNER = r"""
import json, pathlib, sys, unittest
import resource
resource.setrlimit(resource.RLIMIT_NPROC, (128, 128))
project = pathlib.Path('/work/project')
suite = unittest.defaultTestLoader.discover(str(project / 'tests'), top_level_dir=str(project))
result = unittest.TextTestRunner(verbosity=1).run(suite)
summary = {'tests_run': result.testsRun, 'failures': len(result.failures), 'errors': len(result.errors),
           'skipped': len(result.skipped), 'unexpected_successes': len(result.unexpectedSuccesses)}
print('AETHEL_TEST_RESULT=' + json.dumps(summary, separators=(',', ':')), flush=True)
sys.exit(0 if result.wasSuccessful() and not result.unexpectedSuccesses else 1)
"""
    _ISOLATION_SCRIPT = r"""
set -eu
BASE="$1"
LIMIT_SECONDS="$2"
MODE="$3"
ROOT="$BASE/root"
INPUT="$BASE/input"
mount --make-rprivate /
mount -t tmpfs -o size=512m,nosuid,nodev tmpfs "$ROOT"
mkdir -p "$ROOT/proc" "$ROOT/tmp" "$ROOT/dev" "$ROOT/work/project"
/usr/bin/python3 -B "$INPUT/copy_runtime.py" "$ROOT"
cp -R "$INPUT/project/." "$ROOT/work/project/"
cp "$INPUT/runner.py" "$ROOT/aethel-runner.py"
cp "$INPUT/probe.py" "$ROOT/aethel-probe.py"
: > "$ROOT/dev/null"
chmod -R a-w "$ROOT" 
chmod 666 "$ROOT/dev/null"
ln -s usr/bin "$ROOT/bin"
ln -s usr/sbin "$ROOT/sbin"
mount -t tmpfs -o size=128m,nosuid,nodev,noexec tmpfs "$ROOT/tmp"
chmod 1777 "$ROOT/tmp"
mount -t proc -o nosuid,nodev,noexec proc "$ROOT/proc"
/usr/sbin/ip link set lo up
if awk "NR > 1 && \$2 == \"00000000\" { found=1 } END { exit !found }" /proc/net/route; then
  echo 'default route detected' >&2
  exit 71
fi
if [ "$(awk "NR > 2 { n++ } END { print n+0 }" /proc/net/dev)" -ne 1 ]; then
  echo 'unexpected network interfaces detected' >&2
  exit 72
fi
if [ -e "$ROOT/mnt" ] || [ -e "$ROOT/home" ] || [ -e "$ROOT/root" ]; then
  echo 'unexpected host path exposed in chroot' >&2
  exit 73
fi
printf "AETHEL_SANDBOX_ATTESTATION=network-namespace:no-default-route filesystem:bounded-tmpfs+readonly-code capabilities:all-dropped pid-namespace:isolated windows-mounts:none\n"
ulimit -t "$LIMIT_SECONDS"
ulimit -v 1048576
ulimit -f 51200
if [ "$MODE" = verify ]; then
  chroot "$ROOT" /usr/bin/setpriv --bounding-set=-all --inh-caps=-all --ambient-caps=-all --nnp --securebits=+noroot -- /usr/bin/python3 -B /aethel-probe.py
else
  set +e
  HOME=/tmp TMPDIR=/tmp LANG=C.UTF-8 PYTHONPATH=/work/project/src PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 chroot "$ROOT" /usr/bin/setpriv --bounding-set=-all --inh-caps=-all --ambient-caps=-all --nnp --securebits=+noroot -- /usr/bin/python3 -B /aethel-runner.py
  result=$?
  exit "$result"
fi
"""

    def __init__(self, distribution: str = "Ubuntu-24.04") -> None:
        if distribution != "Ubuntu-24.04":
            raise ValueError("only the audited Ubuntu-24.04 WSL distribution is supported")
        self.distribution = distribution
        self.verified = False
        self.sandbox_id = f"wsl-namespace-{uuid4().hex[:12]}"

    def verify(self, timeout_seconds: int = 30) -> bool:
        """Verify the actual namespace, read-only mounts, no-route network, and chroot."""
        result, payload = self._run_isolated(None, timeout_seconds, "verify")
        self.verified = result.sandbox_verified and result.return_code == 0 and not payload.get("probe_failures")
        return self.verified

    def run_tests(
        self,
        project_root: Path,
        timeout_seconds: int,
        python_executable: Path | None = None,
    ) -> SandboxTestResult:
        if not self.verified:
            raise SandboxUnavailable("WSL namespace sandbox must pass verify() before executing candidate code.")
        if python_executable is not None:
            raise SandboxUnavailable("the sandbox owns its Python interpreter; external executables are refused")
        result, _ = self._run_isolated(Path(project_root), timeout_seconds, "tests")
        self.verified = result.sandbox_verified
        return result

    def _run_isolated(
        self,
        project_root: Path | None,
        timeout_seconds: int,
        mode: str,
    ) -> tuple[SandboxTestResult, dict[str, Any]]:
        started = time.perf_counter()
        wsl = shutil.which("wsl.exe") or shutil.which("wsl")
        if os.name != "nt" or not wsl:
            raise SandboxUnavailable("WSL sandbox requires Windows and the audited wsl.exe entry point.")
        timeout = min(max(int(timeout_seconds), 10), 3600)
        sandbox_key = uuid4().hex
        base = f"/tmp/aethel-sbox-{sandbox_key}"
        with tempfile.TemporaryDirectory(prefix="aethel-wsl-input-") as temp:
            local_stage = Path(temp)
            (local_stage / "project").mkdir()
            if project_root is not None:
                root = project_root.resolve(strict=True)
                for name in ("src", "tests"):
                    source = root / name
                    if not source.is_dir():
                        raise SandboxUnavailable(f"sandbox input is missing {name}/")
                    if any(item.is_symlink() for item in source.rglob("*")):
                        raise SandboxUnavailable("sandbox input contains a symbolic link")
                    shutil.copytree(source, local_stage / "project" / name, ignore=shutil.ignore_patterns(
                        "__pycache__", ".pytest_cache", "*.pyc"
                    ))
            else:
                (local_stage / "project" / "src").mkdir()
                (local_stage / "project" / "tests").mkdir()
            (local_stage / "runner.py").write_text(self._TEST_RUNNER, encoding="utf-8", newline="\n")
            (local_stage / "probe.py").write_text(self._PROBE, encoding="utf-8", newline="\n")
            (local_stage / "isolation.sh").write_text(self._ISOLATION_SCRIPT, encoding="utf-8", newline="\n")
            (local_stage / "copy_runtime.py").write_text(self._COPY_RUNTIME, encoding="utf-8", newline="\n")
            converted = self._wsl(wsl, ["/usr/bin/env", "-i", "PATH=/usr/sbin:/usr/bin:/sbin:/bin", "/usr/bin/wslpath", "-a", str(local_stage)], timeout=15)
            if converted.returncode != 0:
                raise SandboxUnavailable("could not convert the temporary input path into WSL.")
            wsl_stage = converted.stdout.strip()
            copied = self._wsl(
                wsl,
                [
                    "/usr/bin/env", "-i", "PATH=/usr/sbin:/usr/bin:/sbin:/bin",
                    "/usr/bin/python3", "-B", "-c", self._COPY_SOURCE,
                    wsl_stage, base,
                ],
                timeout=30,
            )
            if copied.returncode != 0:
                self._cleanup(wsl, base)
                raise SandboxUnavailable("WSL refused to stage the bounded source input.")
            try:
                completed = self._wsl(
                    wsl,
                    [
                        "/usr/bin/env", "-i", "PATH=/usr/sbin:/usr/bin:/sbin:/bin",
                        "/usr/bin/timeout", "--signal=TERM", "--kill-after=3s", f"{timeout}s",
                        "/usr/bin/unshare", "--user", "--map-root-user", "--mount", "--pid", "--fork",
                        "--net", "--ipc", "--uts", "--", "/bin/sh", f"{base}/input/isolation.sh",
                        base, str(timeout), mode,
                    ],
                    timeout=timeout + 20,
                )
            except subprocess.TimeoutExpired:
                self._cleanup(wsl, base)
                raise SandboxUnavailable("WSL sandbox command exceeded its outer timeout and was terminated.")
            finally:
                self._cleanup(wsl, base)

        attested = self._ATTESTATION in completed.stdout
        output_line = next((line[len(self._RESULT):] for line in completed.stdout.splitlines() if line.startswith(self._RESULT)), "")
        try:
            payload = json.loads(output_line) if output_line else {}
        except json.JSONDecodeError:
            payload = {}
        tests_run = int(payload.get("tests_run", 0) or 0)
        skipped = int(payload.get("skipped", 0) or 0)
        result = SandboxTestResult(
            sandbox_id=self.sandbox_id,
            sandbox_verified=attested,
            return_code=int(completed.returncode or 0),
            tests_run=tests_run,
            failures=int(payload.get("failures", 0) or 0),
            errors=int(payload.get("errors", 0) or 0),
            duration_seconds=time.perf_counter() - started,
            metrics={
                "skipped_tests": float(skipped),
                "address_space_limit_mb": 1024.0,
                "root_tmpfs_limit_mb": 512.0,
                "scratch_tmpfs_limit_mb": 128.0,
                "cpu_time_limit_seconds": float(timeout),
                "file_size_limit_kib": 51200.0,
            },
        )
        if mode == "verify" and payload:
            result.failures = int(payload.get("failures", 0) or 0)
        return result, payload

    def _wsl(self, executable: str, arguments: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [executable, "--distribution", self.distribution, "--exec", *arguments],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )

    def _cleanup(self, executable: str, base: str) -> None:
        if not re.fullmatch(r"/tmp/aethel-sbox-[0-9a-f]{32}", base):
            raise SandboxUnavailable("refusing to clean an invalid WSL sandbox path")
        cleanup = "import pathlib,shutil,sys;p=pathlib.Path(sys.argv[1]); assert p.parent == pathlib.Path('/tmp') and p.name.startswith('aethel-sbox-'); shutil.rmtree(p,ignore_errors=True)"
        try:
            self._wsl(
                executable,
                ["/usr/bin/env", "-i", "PATH=/usr/sbin:/usr/bin:/sbin:/bin", "/usr/bin/python3", "-B", "-c", cleanup, base],
                timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
