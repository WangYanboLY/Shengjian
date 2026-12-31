"""Download only the pinned assets in the release manifest, then install wheels offline."""
import concurrent.futures
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from core import ROOT, WIN, BACKEND, SITE, MODEL_DIR, event, Problem, init, assets, wheels, ready, write

CACHE = ROOT / "Downloads"
CURL = str(Path(os.environ["SystemRoot"]) / "System32/curl.exe") if WIN else "/usr/bin/curl"
FLAGS = 0x08000000 if WIN else 0

def digest(path):
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()

def good(path, item):
    return path.is_file() and path.stat().st_size == item["size"] and digest(path) == item["sha256"]

def fetch(path, item):
    path.parent.mkdir(parents=True, exist_ok=True)
    if good(path, item):
        return
    partial = path.with_name(path.name + ".partial")
    for attempt in range(6):
        if partial.exists() and partial.stat().st_size >= item["size"]:
            if good(partial, item):
                partial.replace(path)
                return
            partial.unlink()
        cmd = [CURL, "--disable", "--proto", "=https", "--proto-redir", "=https",
               "--fail", "--location", "--silent", "--show-error", "--connect-timeout", "24",
               "--speed-limit", "512", "--speed-time", "70", "--output", str(partial)]
        if partial.exists() and partial.stat().st_size:
            cmd += ["--continue-at", "-"]
        result = subprocess.run(cmd + [item["url"]], stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, creationflags=FLAGS)
        if good(partial, item):
            partial.replace(path)
            return
        if result.returncode in (22,33,36) and partial.exists():
            partial.unlink()
        if attempt < 5:
            time.sleep(min(12,2 ** attempt))
    reason={6:"域名解析失败",7:"无法连接下载站点",22:"下载站点未返回文件",23:"请检查磁盘空间和写入权限",
            28:"网络连接超时",35:"安全连接失败",60:"无法验证下载站点的证书"}.get(result.returncode,"下载内容不完整或校验未通过")
    raise Problem(path.name+" · "+reason+"。已保留完整的下载，检查后重试。")

def expanded(path, spec):
    return all((path.parent / name).is_file() and digest(path.parent / name)==sha
               for name,sha in spec["unpack"].items())

def unpack(path, spec):
    # No tar extraction by name. Only four regular files with known digests are accepted.
    if expanded(path, spec):
        path.unlink(missing_ok=True)
        return
    want = dict(spec["unpack"])
    with tarfile.open(path, "r|bz2") as archive:
        for member in archive:
            parts = member.name.split("/")
            if len(parts)!=2 or not member.isfile() or parts[1] not in want:
                continue
            name=parts[1]
            tmp=path.parent/(name+".unpacking")
            try:
                with archive.extractfile(member) as src, tmp.open("wb") as out:
                    shutil.copyfileobj(src,out,1024*1024)
                if digest(tmp)!=want[name]:
                    raise Problem("语音模型解包校验失败，请重新准备组件。")
                tmp.replace(path.parent/name)
                del want[name]
            finally:
                tmp.unlink(missing_ok=True)
    if want:
        raise Problem("语音模型包缺少文件。")
    path.unlink()

def check_imports(folder):
    check="import sys;sys.path.insert(0,sys.argv[1]);import numpy, scipy.signal, parselmouth, sherpa_onnx, av"
    if BACKEND=="mlx":check+=";import mlx.core, mlx_audio.tts.utils, mlx_audio.stt.utils"
    result=subprocess.run([sys.executable,"-IB","-c",check,str(folder)],check=False,
           stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=FLAGS,
           env={**os.environ,"HF_HUB_OFFLINE":"1","HF_HUB_DISABLE_TELEMETRY":"1"})
    if result.returncode:
        if WIN:
            raise Problem("组件加载失败。请先安装微软 Visual C++ 2015–2022 x64 运行库，然后重试。")
        raise Problem("组件加载失败。请确认使用 Apple 芯片和 macOS 15 或更新系统，再重试。")

def prepare():
    init()
    CACHE.mkdir(mode=0o700,parents=True,exist_ok=True)
    packs = {CACHE / r["name"]: r for r in wheels()}
    models = {MODEL_DIR / rel:v for rel,v in assets().items()}
    complete = SITE / "complete"
    files = {} if complete.exists() else dict(packs)
    for path, item in models.items():
        if "unpack" not in item or not expanded(path, item):
            files[path]=item
    size=max(1,sum(a["size"] for a in files.values()))
    def report():
        got=0
        for path,info in files.items():
            for part in [path, path.with_name(path.name+".partial")]:
                try:
                    got+=min(part.stat().st_size,info["size"])
                    break
                except FileNotFoundError:
                    pass
        event("progress",fraction=min(1,got/size)*.84,
              message="正在下载和校验组件",detail=f"{got/1e6:.0f} / {size/1e6:.0f} MB")
    report()
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        jobs={pool.submit(fetch,p,i) for p,i in files.items()}
        while jobs:
            done,jobs=concurrent.futures.wait(jobs,timeout=.45)
            report()
            for j in done:
                if j.exception():
                    for wait in jobs:wait.cancel()
                    raise j.exception()
    for path,info in models.items():
        if "unpack" in info and path in files:
            event("progress",fraction=.86,message="正在展开本机语音模型")
            unpack(path,info)
    if not complete.exists():
        event("progress",fraction=.9,message="正在本机安装运行组件")
        with tempfile.TemporaryDirectory(dir=CACHE,prefix="lib-") as folder:
            temp=Path(folder)/"packages"
            # Use relative paths to fit within Windows command-line limits.
            subprocess.run([sys.executable,"-IB","-m","pip","--isolated","--disable-pip-version-check",
                    "install","--no-input","--no-cache-dir","--no-deps","--no-index","--no-compile",
                    "--target",str(temp)]+[p.name for p in packs],cwd=CACHE,check=True,
                    env={**os.environ,"PIP_CONFIG_FILE":os.devnull},
                    stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=FLAGS)
            if SITE.exists():
                raise Problem("本地运行目录不完整。请检查目录权限，再重试。")
            event("progress",fraction=.96,message="正在验证离线运行环境")
            check_imports(temp)
            write(temp / "complete", b"1\n")
            temp.replace(SITE)
    else:
        check_imports(SITE)
    event("progress",fraction=.98,message="正在核对本机模型")
    if not ready():
        raise Problem("模型未通过完整性检查。")
    for p in packs:
        p.unlink(missing_ok=True)
    event("done",fraction=1,message="准备好了")

if __name__=="__main__":
    try:
        prepare()
    except Problem as e:
        event("error",message=str(e))
        sys.exit(1)
    except Exception as e:
        event("error",message="运行组件安装失败，请检查系统版本、可用空间和网络，再重试。"+type(e).__name__)
        sys.exit(1)
