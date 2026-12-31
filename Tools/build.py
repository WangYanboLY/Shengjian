"""Rebuild either desktop distribution from an explicit, source-only list."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile

REPO=Path(__file__).resolve().parents[1]
APP=("assets.json windows.json cadence.py core.py engine.py enroll.py install.py projects.py prosody.py "
     "rewrite.py serve.py styles.py index.html ui.css ui.js mark.svg").split()

def copy(from_path, to_path):
    src=REPO / from_path
    if src.is_symlink() or not src.is_file():
        raise ValueError("Not a source file: "+str(from_path))
    dst=to_path/src.name
    shutil.copyfile(src,dst)
    dst.chmod(0o644)
    return dst

def app(path):
    (path/"App").mkdir(parents=True)
    for n in APP:
        copy("App/"+n,path/"App")
    copy("Launcher/Runtime.json",path)

def scrub(blob,staging):
    for directory in (REPO, staging, Path.home()):
        # Avoid matching system paths such as / or /root in a minimal container.
        if len(str(directory))<8:continue
        for encoding in ("utf-8","utf-16le"):
            if str(directory).lower().encode(encoding) in blob.lower():
                raise ValueError("A private build path was embedded in the executable")

def windows_icons(dst):
    # Reuse the original PNG frames in our Mac icon, without re-encoding them.
    data=(REPO/"Mac/Shengjian.icns").read_bytes()
    pngs={}
    i=8
    while i<len(data):
        kind,size=struct.unpack_from(">4sI",data,i)
        if size<=8 or i+size>len(data):raise ValueError("Malformed icon resource")
        png=data[i+8:i+size]
        if png.startswith(b"\x89PNG"):
            width,height=struct.unpack_from(">II",png,16)
            if width==height and width<=256:pngs[width]=png
        i+=size
    if 256 not in pngs:raise ValueError("Missing large application icon")
    index=struct.pack("<HHH",0,1,len(pngs))
    body=b""
    for size,png in sorted(pngs.items()):
        index+=struct.pack("<BBBBHHII",size%256,size%256,0,0,1,32,len(png),6+16*len(pngs)+len(body))
        body+=png
    dst.write_bytes(index+body)

def windows(root,out):
    work=root/"Win"
    app(work)
    copy("Launcher/main_windows.go",work)
    # GOPATH mode records an absolute path in the binary even with -trimpath.
    # Give Go a stable package identity and keep this build entirely offline.
    (work/"go.mod").write_text("module github.com/WangYanboLY/Shengjian/Launcher\n\ngo 1.22\n",encoding="ascii")
    copy("Launcher/app.manifest",work)
    windows_icons(work/"Studio.ico")
    subprocess.run(["rsrc","-arch","amd64","-manifest","app.manifest","-ico","Studio.ico","-o","icon_windows_amd64.syso"],cwd=work,check=True)
    name=out/"Shengjian-Windows-x64.exe"
    env={**os.environ,"GOOS":"windows","GOARCH":"amd64","CGO_ENABLED":"0",
         "GOTOOLCHAIN":"local","GO111MODULE":"on","GOPROXY":"off"}
    subprocess.run(["go","build","-trimpath","-buildvcs=false","-ldflags=-s -w -H=windowsgui -buildid=",
                    "-o",str(name),"."],cwd=work,env=env,check=True)
    header=name.read_bytes()[:4096]
    scrub(name.read_bytes(),root)
    assert header[:2]==b"MZ" and b"PE\0\0\x64\x86" in header
    return name

def mac(root,out):
    bundle=root/"声笺 Studio.app"
    info=bundle/"Contents"
    bin=info/"MacOS"
    bin.mkdir(parents=True)
    app(info/"Resources")
    copy("Mac/Info.plist",info)
    copy("Mac/Shengjian.icns",info/"Resources")
    subprocess.run(["xcrun","swiftc","-target","arm64-apple-macosx15.0","-swift-version","5",
             "-O","-parse-as-library","-module-name","ShengjianStudio","Mac/Studio.swift",
             "-o",str(bin/"Shengjian")],cwd=REPO,check=True)
    scrub((bin/"Shengjian").read_bytes(),root)
    subprocess.run(["codesign","--force","--sign","-","--timestamp=none",str(bundle)],check=True)
    subprocess.run(["codesign","--verify","--strict","--deep",str(bundle)],check=True)
    name=out/"Shengjian-macOS-arm64.zip"
    subprocess.run(["ditto","-ck","--norsrc","--keepParent",str(bundle),str(name)],check=True)
    return name

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--output",type=Path,required=True,help="folder for final release files")
    parser.add_argument("--target",choices=["mac","windows","both"],default="both")
    args=parser.parse_args()
    out=args.output.expanduser().resolve()
    out.mkdir(parents=True,exist_ok=True)
    jobs={"windows":[windows],"mac":[mac],"both":[mac,windows]}[args.target]
    with tempfile.TemporaryDirectory(prefix="shengjian-build-") as directory:
        entries=[]
        for fn in jobs:
            result=fn(Path(directory),out)
            line=hashlib.sha256(result.read_bytes()).hexdigest()+"  "+result.name
            print(line,flush=True)
            entries.append(line)
        if len(jobs)>1:
            (out/"SHA256SUMS.txt").write_text("\n".join(entries)+"\n",encoding="ascii")

if __name__=="__main__":main()
