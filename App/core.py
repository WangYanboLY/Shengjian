"""Small, dependency-free boundary shared by the local UI and its workers."""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sys

os.umask(0o077)
HERE = Path(__file__).resolve().parent
WIN = sys.platform == "win32"
DEFAULT_HOME = ((Path(os.environ["LOCALAPPDATA"]) if WIN else
                 Path.home() / "Library/Application Support") / "Shengjian")
ROOT = Path(os.getenv("SHENGJIAN_HOME", DEFAULT_HOME)).resolve()
BACKEND = os.getenv("SHENGJIAN_BACKEND", "cpu" if WIN else "mlx")
if BACKEND not in ("mlx", "cpu"):
    raise ValueError("unknown backend")
SPEC = json.loads((HERE / "assets.json").read_text("utf-8"))
WINDOWS_EXTRAS = (HERE / "windows.json").read_bytes() if WIN else b""
LIB_VERSION = hashlib.sha256((HERE / "assets.json").read_bytes()+WINDOWS_EXTRAS).hexdigest()[:12]
SITE = ROOT / ("Packages-" + LIB_VERSION + "-" + BACKEND)
MODEL_DIR = ROOT / "Models"
SPEAKERS = ROOT / "Voices"
STATE = ROOT / "Studio.json"
if str(SITE) not in sys.path:
    sys.path.insert(1, str(SITE))

class Problem(Exception):
    """A deliberately user-facing message. Do not interpolate submitted text or credentials."""

def threads(normal):
    """A local cap for audio workers, also respected by batch and CLI imports."""
    try:
        requested=int(os.environ.get("SHENGJIAN_THREADS",normal))
    except (TypeError,ValueError):
        requested=normal
    return max(1,min(requested,normal,os.cpu_count() or 1))

def limit_math(env):
    for key in ("OPENBLAS_NUM_THREADS","MKL_NUM_THREADS","OMP_NUM_THREADS",
                "VECLIB_MAXIMUM_THREADS","NUMEXPR_NUM_THREADS","BLIS_NUM_THREADS"):
        env[key]="1"
    env["SHENGJIAN_THREADS"]="1"
    return env

def init():
    for path in [ROOT, SPEAKERS, MODEL_DIR]:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not WIN:
        ROOT.chmod(0o700)

def event(kind, **kw):
    print(json.dumps(dict(event=kind, **kw), ensure_ascii=True), flush=True)

def write(path, data):
    path = Path(path)
    tmp = path.with_name("." + path.name + "-" + secrets.token_hex(6))
    try:
        with tmp.open("xb") as out:
            out.write(data)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)

def save(path, obj):
    write(path, (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode())

def read(path):
    return json.loads(Path(path).read_text("utf-8"))

def speaker(key):
    if key == "local":
        return ROOT / "Voice"
    if not isinstance(key,str) or not re.fullmatch(r"[a-f0-9]{24}", key):
        raise Problem("请先选择本机声音。")
    result = SPEAKERS / key
    if result.is_symlink():
        raise Problem("声音目录需要是本机文件夹。")
    return result

def complete(path):
    return all((path / part).is_file() for part in
               ("rhythm.json", "casual.wav", "casual.txt", "bright.wav", "bright.txt"))

def offline():
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                      DO_NOT_TRACK="1", TOKENIZERS_PARALLELISM="false")
    def block(event, args):
        if event in {"socket.connect", "socket.bind", "socket.sendto", "socket.getaddrinfo"}:
            raise PermissionError("音频处理只在本机进行。")
    sys.addaudithook(block)

def assets():
    return SPEC["models"]["common"] | SPEC["models"][BACKEND]

def wheels():
    import platform
    level = 0 if WIN else int(platform.mac_ver()[0].split(".")[0])
    if WIN:
        yield from json.loads(WINDOWS_EXTRAS)
    for pack in SPEC["wheels"]:
        if BACKEND != "mlx" and pack["package"] not in SPEC["common"]:
            continue
        matches = [w for w in pack["wheels"] if (w["minOS"] == 0 if WIN else 0 < w["minOS"] <= level)]
        if not matches:
            raise Problem("这台设备缺少兼容的运行组件。支持 Windows x64 和 macOS 15 以上的 Apple 芯片。")
        yield max(matches, key=lambda w:w["minOS"])

def planned_size():
    return sum(r["size"] for r in assets().values()) + sum(w["size"] for w in wheels())

def ready():
    try:
        if not (SITE / "complete").is_file():
            return False
        for relative, spec in assets().items():
            target = MODEL_DIR / relative
            if "unpack" in spec:
                if not all((target.parent / n).is_file() for n in spec["unpack"]):
                    return False
            elif not target.is_file() or target.stat().st_size != spec["size"]:
                return False
        return True
    except OSError:
        return False
