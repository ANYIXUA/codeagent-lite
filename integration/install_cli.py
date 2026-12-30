"""Build and verify the CLI outside the checkout, then retain the tested wheel."""

from email.parser import BytesParser
from hashlib import sha256
from importlib import metadata
from io import BytesIO
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from zipfile import BadZipFile, ZipFile


def validate_wheel(data):
    """Reject unexpected archive paths, package identity or runtime dependencies."""
    info = "codeagent_lite-0.1.0.dist-info/"
    with ZipFile(BytesIO(data)) as archive:
        names = archive.namelist()
        if len(set(names)) != len(names) or info + "METADATA" not in names:
            raise ValueError("duplicate files or missing metadata")
        for name in names:
            if re.fullmatch(r"codeagent_lite/\w+\.py", name):
                continue
            if (not name.startswith(info) or "\\" in name
                    or any(part in ("", ".", "..") for part in name.split("/"))):
                raise ValueError("unexpected wheel member")
        metadata = BytesParser().parsebytes(archive.read(info + "METADATA"), headersonly=True)
        # Older setuptools releases put LICENSE directly under .dist-info.
        licenses = [archive.read(info + path) for path in ("licenses/LICENSE", "LICENSE")
                    if info + path in names]
    if (metadata.defects or len(metadata.get_all("Name", [])) != 1
            or re.sub(r"[-_.]+", "-", metadata["Name"].lower()) != "codeagent-lite"
            or metadata.get_all("Version") != ["0.1.0"]):
        raise ValueError("unexpected distribution metadata")
    if "Requires-Dist" in metadata or "Requires-External" in metadata:
        raise ValueError("unexpected runtime dependency")
    return metadata, licenses


def validate_documents(metadata, licenses, readme, license_bytes):
    body = (metadata.get_payload(decode=True) or b"").decode("utf-8").replace("\r\n", "\n")
    if not readme.strip() or body.rstrip("\n") != readme.rstrip("\n"):
        raise ValueError("missing or different README")
    # METADATA folds the license header, but the archived file must match byte for byte.
    fields = metadata.get_all("License", [])
    if (licenses != [license_bytes] or not license_bytes.strip() or len(fields) != 1
            or str(fields[0]).split() != license_bytes.decode("utf-8").split()):
        raise ValueError("missing or different license")


def at_least(name, major=0, minor=0):
    try:
        version = metadata.version(name)
    except metadata.PackageNotFoundError:
        return False
    match = re.match(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?", version)
    if not match:
        return False
    release = tuple(map(int, match.groups("0")))
    floor = (major, minor, 0)
    if release != floor:
        return release > floor
    # At the threshold a pre-release or development build is still too old.
    return not re.search(r"a|b|rc|dev", version[match.end():].split("+")[0], re.I)


def missing_requirement(no_isolation):
    if not at_least("pip", 22, 3):
        return "pip>=22.3"
    if no_isolation:
        if not at_least("setuptools", 68):
            return "setuptools>=68"
        if not at_least("setuptools", 70, 1) and not at_least("wheel"):
            return "wheel"


ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
PYTHON = sys.executable
WHEEL_NAME = "codeagent_lite-0.1.0-py3-none-any.whl"


class Failure(Exception):
    """Only controlled diagnostics may be printed by the parent process."""


def diagnostics(error):
    if isinstance(error, Failure):
        return error.args
    if isinstance(error, (OSError, subprocess.SubprocessError)):
        return ("AC-06 installation check: filesystem or subprocess failure",)
    return ("AC-06 installation check: unexpected failure",)


def require(condition, message):
    if not condition:
        raise Failure(message)


def snapshot():
    files = (p for d in ("codeagent_lite", "tests", "integration", "docs", ".github")
             for p in (ROOT / d).rglob("*"))
    return {p.relative_to(ROOT): sha256(p.read_bytes()).digest()
            for p in [*ROOT.iterdir(), *files] if p.is_file()}


def dist_files():
    return {p for p in DIST.rglob("*") if p.is_file()}


def invoke(cmd, cwd, env, data=b""):
    result = subprocess.run(cmd, cwd=cwd, env=env, input=data, capture_output=True, timeout=180)
    return result.returncode, result.stdout, result.stderr


def run_setup(cmd, tmp, env, label):
    code, out, err = invoke(cmd, tmp, env)
    if code:
        # Keep only known diagnostic categories, never URLs or arbitrary pip text.
        messages = ("connection", "timeout", "certificate verify failed", "permission denied",
                    "no matching distribution", "subprocess-exited-with-error", "error")
        tail = (err or out).decode("utf-8", "replace").lower().splitlines()[-3:]
        reasons = [next((m for m in messages if m in line), "[redacted]") for line in tail]
        raise Failure(f"{label}: exit {code} " + " | ".join(reasons))


def build(tmp, env, no_isolation):
    src, out = tmp / "src", tmp / "out"
    package = src / "codeagent_lite"
    package.mkdir(parents=True)
    out.mkdir()
    for name in ("pyproject.toml", "README.md", "LICENSE"):
        shutil.copyfile(ROOT / name, src / name)
    for path in (ROOT / package.name).glob("*.py"):
        shutil.copyfile(path, package / path.name)
    cmd = [PYTHON, "-m", "pip", "wheel", "--no-deps", "--no-input", "--disable-pip-version-check"]
    if no_isolation:
        cmd.append("--no-build-isolation")
    sources = ("PIP_INDEX_URL", "PIP_EXTRA_INDEX_URL", "PIP_NO_INDEX", "PIP_FIND_LINKS",
               "PIP_CERT", "PIP_TRUSTED_HOST")
    build_env = env | {key: os.environ[key] for key in sources if key in os.environ}
    run_setup([*cmd, "-w", out, src], tmp, build_env, "AC-06 build")
    wheels = list(out.glob("*.whl"))
    require(len(wheels) == 1, "AC-06 build: expected one wheel")
    wheel = wheels[0]
    require(wheel.name == WHEEL_NAME, "AC-06 build: unexpected wheel filename")
    try:
        metadata, licenses = validate_wheel(wheel.read_bytes())
        validate_documents(metadata, licenses, (ROOT / "README.md").read_text(encoding="utf-8"),
                           (ROOT / "LICENSE").read_bytes())
    except (ValueError, BadZipFile):
        raise Failure("AC-06 wheel: invalid contents or metadata") from None
    return wheel


def install(tmp, env, wheel):
    venv = tmp / "venv"
    run_setup([PYTHON, "-m", "venv", "--without-pip", venv], tmp, env, "AC-01 venv")
    windows = os.name == "nt"
    scripts = venv / ("Scripts" if windows else "bin")
    python = scripts / ("python.exe" if windows else "python")
    cli = scripts / ("codeagent-lite.exe" if windows else "codeagent-lite")
    site = venv / ("Lib" if windows else f"lib/python{sys.version_info.major}.{sys.version_info.minor}") / "site-packages"
    require(site.is_dir() and not any(site.glob("*.dist-info")), "AC-01 venv: not empty")
    run_setup([PYTHON, "-m", "pip", "--python", python, "install", "--no-index", "--no-deps", wheel],
              tmp, env, "AC-01 install")
    require(cli.is_file(), "AC-01 install: console script missing")
    return python, cli, site


MODULE_CHECK = """
import runpy, sys
s0 = set(sys.modules)
sys.argv = ["codeagent-lite", "demo"]
try:
    runpy.run_module("codeagent_lite", run_name="__main__")
except SystemExit as exit:
    if exit.code != 0:
        raise
else:
    sys.exit(1)
s1 = set(sys.modules)
roots = {name.partition(".")[0] for name in s1 - s0}
del s0, s1
bad = roots - sys.stdlib_module_names - {"codeagent_lite"}
import json
print("MODULE_CHECK", json.dumps([sorted(roots), sorted(bad)]))
"""


def verify(outside, env, python, cli, site):
    before = sorted(outside.iterdir())
    require(not before, "AC-04 working directory: not empty")
    for args, data in [(["demo"], b""), (["review"], b"yes\n"), (["demo", "--yes"], b"")]:
        source = invoke([PYTHON, "-B", "-S", "-m", "codeagent_lite", *args], ROOT, env, data)
        installed = invoke([cli, *args], outside, env, data)
        code, out, err = installed
        if args == ["demo"]:
            require(code == 0 and not err and b"completed verified" in out
                    and b"turns=2 executions=1" in out and b"includes_three=false" in out,
                    "AC-01 demo: unexpected result")
            print("PASS AC-01 offline installation and demo")
            require(sorted(outside.iterdir()) == before, "AC-04 demo: directory changed")
        elif args == ["review"]:
            executing = rb"^\d+ turn=\d+ call=\d+ mark_reviewed \S+ executing "
            require(code == 3 and not err and b"confirmation_unavailable" in out
                    and b"includes_three" not in out and not re.search(executing, out, re.M),
                    "AC-02 review: unexpected confirmation or execution")
        else:
            require(code == 1 and not out and err.strip() == b"failed invalid_config",
                    "AC-02 invalid option: incorrect response")
        require(source == installed, "AC-02 entry points: output or exit status differs")
    print("PASS AC-02 demo, piped review and invalid option match")

    probe = "import codeagent_lite, json; print(json.dumps(codeagent_lite.__file__))"
    code, out, err = invoke([python, "-I", "-c", probe], outside, env)
    require(code == 0 and not err and out.strip(), "AC-04 import: probe failed")
    module = Path(json.loads(out)).resolve()
    require(module.is_file() and module.is_relative_to(site.resolve())
            and not module.is_relative_to(ROOT), "AC-04 import: unexpected origin")

    code, out, err = invoke([python, "-I", "-c", MODULE_CHECK], outside, env)
    line = out.splitlines()[-1] if out else b""
    require(code == 0 and not err and b"completed verified" in out and line.startswith(b"MODULE_CHECK "),
            "AC-10 imports: demo or probe failed")
    roots, bad = json.loads(line.removeprefix(b"MODULE_CHECK "))
    require("codeagent_lite" in roots and not bad, "AC-10 imports: unexpected module set")
    print("PASS AC-10 runtime import delta")
    require(sorted(outside.iterdir()) == before, "AC-04 working directory: files left behind")
    print("PASS AC-04 virtual environment origin and empty working directory")


def exercise(no_isolation):
    baseline = snapshot()
    primary = None
    tmp = Path(tempfile.mkdtemp(prefix="codeagent-lite-install-")).resolve()
    try:
        require(not tmp.is_relative_to(ROOT), "AC-04 temporary directory: inside checkout")
        env = {k: v for k, v in os.environ.items()
               if not k.upper().startswith(("CODEAGENT_LITE_", "PIP_"))
               and k.upper() not in {"PYTHONPATH", "PYTHONHOME"}}
        env.update(TEMP=str(tmp), TMP=str(tmp), TMPDIR=str(tmp), PYTHONDONTWRITEBYTECODE="1",
                   PIP_CONFIG_FILE=os.devnull, PIP_NO_CACHE_DIR="1",
                   PIP_DISABLE_PIP_VERSION_CHECK="1", PIP_NO_INPUT="1")
        outside = tmp / "outside"
        outside.mkdir()
        wheel = build(tmp, env, no_isolation)
        python, cli, site = install(tmp, env, wheel)
        verify(outside, env, python, cli, site)
        return wheel.name, wheel.read_bytes()
    except Exception as error:
        primary = error
        raise
    finally:
        try:
            shutil.rmtree(tmp)
            require(not tmp.exists() and snapshot() == baseline,
                    "AC-06 cleanup: residue or checkout changed")
        except Exception as cleanup:
            earlier = diagnostics(primary) if primary is not None else ()
            reason = str(cleanup) if isinstance(cleanup, Failure) else "AC-06 cleanup: verification failed"
            raise Failure(*earlier, reason) from None


def publish(name, data, before):
    require(name == WHEEL_NAME, "AC-06 output: unexpected wheel filename")
    target = DIST / name
    message = f"PASS AC-06 wheel, metadata, cleanup and dist/{name} SHA-256={sha256(data).hexdigest()}"
    DIST.mkdir(exist_ok=True)
    # Stage on the same filesystem. The previous wheel stays intact until replacement.
    stream = tempfile.NamedTemporaryFile(dir=DIST, suffix=".tmp", delete=False)
    staged = Path(stream.name)
    try:
        with stream:
            stream.write(data)
        require(staged.read_bytes() == data and dist_files() == before | {staged},
                "AC-06 output: staging failed or dist changed")
        os.replace(staged, target)
    except BaseException as error:
        try:
            staged.unlink(missing_ok=True)
        except Exception:
            raise Failure(*diagnostics(error), "AC-06 cleanup: staging file removal failed") from None
        raise
    return message


def check(no_isolation):
    rules = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    require(any(rule.partition("#")[0].strip() in ("dist", "dist/") for rule in rules),
            "AC-06 output: dist not ignored")
    require(DIST.resolve() == DIST, "AC-06 output: redirected dist directory")
    before = dist_files()
    try:
        name, data = exercise(no_isolation)
        require(dist_files() == before, "AC-06 output: dist changed before cleanup")
        return publish(name, data, before)
    except Exception as error:
        try:
            changed = dist_files() != before
        except Exception:
            raise Failure(*diagnostics(error), "AC-06 output: dist rescan failed") from None
        if changed:
            raise Failure(*diagnostics(error), "AC-06 output: dist changed on failure") from None
        raise


def report_success(line):
    """After os.replace the tested wheel is final, even if a log sink fails."""
    for stream in (sys.stdout, sys.stderr):
        if stream is None:
            continue
        try:
            print(line, file=stream, flush=True)
            return
        except Exception:
            # CPython retries flushing system streams at shutdown (exit 120 on error).
            if stream is sys.__stdout__:
                sys.stdout = None
            elif stream is sys.__stderr__:
                sys.stderr = None


def main():
    print(sys.platform, sys.version.replace("\n", " "), sys.executable, flush=True)
    if sys.argv[1:] not in ([], ["--no-build-isolation"]):
        print("FAIL AC-06 arguments: invalid option")
        print("RESULT FAIL")
        return 1
    no_isolation = bool(sys.argv[1:])
    try:
        missing = missing_requirement(no_isolation)
        if missing:
            print(f"BLOCKED {missing} required")
            print("RESULT BLOCKED")
            return 2
        receipt = check(no_isolation)
    except Exception as error:
        for diagnostic in diagnostics(error):
            print("FAIL", diagnostic)
    else:
        report_success(receipt)
        report_success("RESULT PASS")
        return 0
    print("RESULT FAIL")
    return 1


if __name__ == "__main__":
    sys.exit(main())
