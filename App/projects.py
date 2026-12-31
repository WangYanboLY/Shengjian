"""Private voice profiles, reusable reading styles and two recent takes for comparison."""
import datetime
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
from core import (ROOT, HERE, WIN, SPEAKERS, STATE, BACKEND, Problem, write, save, read, init,
                  speaker, complete, ready, planned_size, limit_math)
from styles import DEFAULTS, bank, style, suggest
import rewrite

def label(raw):
    val=str(raw).strip()
    if not 1<=len(val)<=36 or any(ord(c)<32 for c in val):
        raise Problem("请填写 1 至 36 字的声音名称。")
    return val

def public_profile(key):
    folder=speaker(key)
    p=read(folder/"rhythm.json")
    keys=("short","long","sample_count","total_seconds","source_seconds","pause_count","char_rate",
          "f0_hz","reference_count","bank_count","observed_short","observed_long")
    local={"name":"原来的声音"} if key=="local" else {"name":"我的声音"}
    if (folder/"speaker.json").is_file():
        local=read(folder/"speaker.json")
    return dict(id=key,name=local["name"],profile={k:p.get(k) for k in keys},
                refs=bank(folder),removable=key!="local" and local.get("createdBy")=="shengjian")

def terminate(p,soft=False):
    if not p or p.poll() is not None:return
    if soft and p.stdin:
        try:
            p.stdin.close()
            p.wait(timeout=2)
            return
        except (BrokenPipeError,OSError,subprocess.TimeoutExpired):
            pass
    if WIN:
        tool=Path(os.environ["SystemRoot"])/"System32/taskkill.exe"
        subprocess.run([str(tool),"/pid",str(p.pid),"/T","/F"],stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL,creationflags=0x08000000)
    else:
        try:os.killpg(p.pid,signal.SIGKILL)
        except ProcessLookupError:pass
    if p.poll() is None:p.kill()
    p.wait()

class Studio:
    def __init__(self,folder):
        init()
        self.session=Path(folder)
        self.output=self.session/"audio"
        self.output.mkdir(mode=0o700)
        self.lock=threading.RLock()
        self.prefs=read(STATE) if STATE.is_file() else {}
        self.render=None
        self.previous=None
        self.worker=None
        self.active=None
        self.task=None
        self.status={"running":False}
        self.upload=None
        self.stop=False
        self.closed=False
        self.last_use=time.monotonic()

    def voices(self):
        keys=[f.name for f in sorted(SPEAKERS.iterdir(),key=lambda d:d.stat().st_mtime,reverse=True)
              if len(f.name)==24 and not f.name.startswith(".") and f.is_dir() and not f.is_symlink() and complete(f)]
        if complete(speaker("local")):keys.append("local")
        return [public_profile(k) for k in keys]

    def get_state(self):
        with self.lock:
            voices=self.voices()
            return dict(ready=ready(),download=planned_size(),backend=BACKEND,
                        personas=self.prefs.get("personas",DEFAULTS),defaults=DEFAULTS,
                        active=self.prefs.get("active","original"),selected=self.prefs.get("selected",""),
                        voices=voices,api=rewrite.settings(),job=self.status.copy(),audio=self.render,previous=self.previous)

    def select(self,data):
        key=data["speaker"]
        if key and not complete(speaker(key)):raise Problem("声音文件不完整。")
        personas=[style(p) for p in data["personas"]]
        ids={p["id"] for p in personas}
        if not 1<=len(personas)<=100 or len(ids)!=len(personas) or data["active"] not in ids:
            raise Problem("请保留至少一种人格，检查名称后重试。")
        with self.lock:
            self.prefs=dict(personas=personas,active=data['active'],selected=key)
            save(STATE,self.prefs)
        return {"ok":True}

    def ref(self,data):
        directory=speaker(data["speaker"])
        key=data["ref"]
        if key not in {r["key"] for r in bank(directory)}:
            raise Problem("找不到参考片段。")
        return directory/key

    def voice_edit(self,data):
        with self.lock:
            self.ensure_idle()
            key=data["speaker"];folder=speaker(key)
            if not complete(folder):raise Problem("找不到这套声音。")
            if data.get("remove"):
                if key=="local" or not public_profile(key)["removable"] or data.get("confirm")!=key:
                    raise Problem("无法移除此声音。")
                if self.worker:terminate(self.worker,soft=True);self.worker=None
                self.forget_audio(key)
                shutil.rmtree(folder)
                if self.prefs.get("selected")==key:self.prefs.pop("selected")
                save(STATE,self.prefs)
            else:
                name=label(data["name"])
                text=str(data["text"]).strip()
                if not 1<=len(text)<=200 or "<|" in text or "|>" in text:
                    raise Problem("请输入和参考片段相符的原话。")
                target=self.ref(data).with_suffix(".txt")
                if text!=target.read_text("utf8").strip():write(target,(text+"\n").encode())
                meta=folder/"speaker.json"
                cfg=read(meta) if meta.exists() else {}
                cfg.update(name=name);save(meta,cfg)
        return self.get_state()

    def forget_audio(self,key):
        for name in ("render","previous"):
            take=getattr(self,name)
            if take and take["speaker"]==key:
                (self.output/(take["id"]+".wav")).unlink(missing_ok=True)
                setattr(self,name,None)
        if not self.render:
            self.render,self.previous=self.previous,None

    def remember_audio(self,take):
        if self.previous:
            (self.output/(self.previous["id"]+".wav")).unlink(missing_ok=True)
        self.previous,self.render=self.render,take

    def audio(self,path):
        with self.lock:
            for take in (self.render,self.previous):
                if take and path=="/audio/"+take["id"]:
                    return (self.output/(take["id"]+".wav")).read_bytes()
        return None

    def ensure_idle(self):
        if self.status["running"] or self.closed:raise Problem("请先等待当前任务完成，或取消任务。")

    def new_upload(self,data):
        name=label(data["name"])
        n=int(data["count"])
        if not 1<=n<=2000:raise Problem("请选择 1 至 2000 个本机音频文件。")
        if data.get("consent") is not True:raise Problem("请确认你有权使用这些录音。")
        with self.lock:
            self.ensure_idle()
            if not ready():raise Problem("请先准备本机组件。")
            if self.upload:shutil.rmtree(self.upload["path"],ignore_errors=True)
            tag=secrets.token_hex(12)
            path=self.session/tag
            (path/"input").mkdir(parents=True)
            self.upload=dict(tag=tag,path=path,total=n,done=0,name=name,quiet=data.get("quiet",True) is not False)
        return {"tag":tag}

    def append(self,tag,stream,size):
        with self.lock:
            item=self.upload
            if not item or item["tag"]!=tag or item["done"]>=item["total"]:
                raise Problem("录音导入已结束，请重新选择文件。")
            target=item["path"]/"input"/("%05d"%item["done"])
        if not 0<size<=2*1024**3:raise Problem("单个文件需要小于 2 GB。")
        with target.open("xb") as f:
            while size:
                b=stream.read(min(1024**2,size))
                if not b:raise Problem("读取音频中断。")
                f.write(b);size-=len(b)
        with self.lock:item["done"]+=1
        return {"ok":True}

    def start(self,kind,payload):
        with self.lock:
            self.ensure_idle()
            if kind=="enroll":
                if not self.upload or self.upload["tag"]!=payload["tag"] or self.upload["done"]!=self.upload["total"]:
                    raise Problem("录音尚未全部导入。")
                payload=self.upload;self.upload=None
            if kind=="say":
                if not ready():raise Problem("请先准备本机组件。")
                if not complete(speaker(payload["speaker"])):raise Problem("请先添加声音。")
                text=str(payload["text"]).strip()
                if not 1<=len(text)<=16000:raise Problem("每次请朗读 1 至 16000 个字。")
                payload=dict(text=text,style=style(payload["style"]),speaker=payload["speaker"],
                             reuse=(payload.get("reuse") is True),
                             previous=self.render["id"] if self.render else "")
            tag=secrets.token_hex(12)
            self.stop=False
            self.status=dict(id=tag,kind=kind,running=True,fraction=0,message="正在本机准备")
            self.task=threading.Thread(target=self.run,args=(kind,tag,payload),daemon=True)
            self.task.start()
        return {"id":tag}

    def report(self,obj):
        messages={"load":"正在加载本机模型","ready":"正在准备朗读","format":"正在调整重读和停顿",
                  "reading":f"正在合成第 {obj.get('index',1)} 段，共 {obj.get('count',1)} 段"}
        with self.lock:
            self.status.update(fraction=max(self.status["fraction"],obj.get("fraction",0)),
                  message=messages.get(obj["event"],obj.get("message","正在处理")),detail=obj.get("detail",""))

    def call(self,command,path,resident=False,quiet=False):
        with self.lock:
            if self.stop:raise Problem("已取消。")
            if resident and self.worker and self.worker.poll() is None:
                self.active=self.worker
                return self.worker
            opt={"creationflags":0x08000000} if WIN else {"start_new_session":True}
            env={**os.environ,"TMPDIR":str(path),"TEMP":str(path),"TMP":str(path),
                 "SHENGJIAN_HOME":str(ROOT),"SHENGJIAN_BACKEND":BACKEND}
            if quiet:
                limit_math(env)
                if WIN:opt["creationflags"]|=subprocess.BELOW_NORMAL_PRIORITY_CLASS
            p=subprocess.Popen([sys.executable,"-IBu",str(HERE/command)],cwd=path,env=env,
                 stdin=subprocess.PIPE if resident else subprocess.DEVNULL,stdout=subprocess.PIPE,
                 stderr=subprocess.DEVNULL,**opt)
            self.active=p
            if resident:self.worker=p
            return p

    def watch(self,p,tag=None):
        for line in p.stdout:
            try:msg=json.loads(line)
            except (ValueError,UnicodeError):continue
            if tag and msg.get("id")!=tag:continue
            if msg.get("event")=="error":raise Problem(msg.get("message","任务未完成。"))
            if msg.get("event")=="done":return msg
            if "event" in msg:self.report(msg)
        raise Problem("本机处理进程提前结束。请重试或检查运行组件。")

    def run(self,kind,tag,payload):
        result={}
        problem=None
        staging=None
        try:
            if kind=="say":
                p=self.call("engine.py",self.output,True)
                p.stdin.write((json.dumps(dict(id=tag,**payload))+"\n").encode())
                p.stdin.flush()
                output=self.watch(p,tag)
                with self.lock:
                    if self.stop:raise Problem("已取消。")
                    self.remember_audio(dict(id=tag,seconds=output["seconds"],speaker=payload["speaker"],
                       name=payload["style"]["name"],rate=payload["style"]["speed"],references=output.get("references",[])))
                    result.update(audio=self.render,previous=self.previous)
            elif kind in ("enroll","install"):
                if kind=="install":
                    staging=self.session/("prepare-"+tag);staging.mkdir()
                else:staging=payload["path"]
                p=self.call("install.py" if kind=="install" else "enroll.py",staging,quiet=kind=="enroll" and payload["quiet"])
                self.watch(p)
                if p.wait():raise Problem("本机准备未完成。")
                with self.lock:
                    if self.stop:raise Problem("已取消。")
                    if kind=="enroll":
                        folder=staging/"created";key=secrets.token_hex(12)
                        if not complete(folder):raise Problem("声音文件不完整。")
                        save(folder/"speaker.json",dict(name=payload["name"],createdBy="shengjian"))
                        # A redirected Windows TEMP may be on another drive.
                        importing=SPEAKERS/("."+key)
                        try:
                            shutil.copytree(folder,importing)
                            importing.replace(speaker(key))
                        finally:
                            if importing.exists():shutil.rmtree(importing,ignore_errors=True)
                        self.prefs["selected"]=key;save(STATE,self.prefs);result["speaker"]=key
            else:raise Problem("未知任务。")
        except Problem as exc:
            problem=str(exc)
        except Exception as exc:
            problem="本机任务未完成。请重试。（"+type(exc).__name__+"）"
        finally:
            if staging:shutil.rmtree(staging,ignore_errors=True)
            with self.lock:
                if self.stop:problem="已取消，原有声音保留。"
                if problem:
                    if self.active and self.active.poll() is None:terminate(self.active)
                    if self.active is self.worker:self.worker=None
                    for ext in (".part",".wav"):
                        if not self.render or self.render["id"]!=tag:
                            (self.output/(tag+ext)).unlink(missing_ok=True)
                self.active=None
                self.last_use=time.monotonic()
                self.status=dict(id=tag,kind=kind,running=False,cancelled=self.stop,error=problem,**result)

    def cancel(self):
        with self.lock:
            if self.upload:
                shutil.rmtree(self.upload["path"],ignore_errors=True)
                self.upload=None
            if self.status["running"]:
                self.stop=True
                terminate(self.active)
        return {"ok":True}

    def unload(self):
        with self.lock:
            if self.worker and not self.status["running"] and time.monotonic()-self.last_use>240:
                terminate(self.worker,soft=True)
                self.worker=None

    def close(self):
        self.closed=True
        self.cancel()
        if self.task:self.task.join(timeout=4)
        terminate(self.worker,soft=True)
