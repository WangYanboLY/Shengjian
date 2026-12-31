"""One ephemeral loopback session with a capability delivered to the local window."""
from pathlib import Path
import http.server
import json
import os
import re
import secrets
import sys
import tempfile
import threading
import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
from core import HERE, WIN, ROOT, speaker, read, Problem
from projects import Studio
from styles import suggest
import rewrite

STATIC={"/":("index.html","text/html; charset=utf-8"),"/ui.css":("ui.css","text/css"),
        "/ui.js":("ui.js","text/javascript"),"/mark.svg":("mark.svg","image/svg+xml")}
POLICY=("default-src 'none'; script-src 'self'; connect-src 'self'; media-src blob:; "
        "img-src 'self' blob:; style-src 'self' 'unsafe-inline'; base-uri 'none'; "
        "form-action 'none'; frame-ancestors 'none'; object-src 'none'")

class Handler(http.server.BaseHTTPRequestHandler):
    server_version="Shengjian"
    sys_version=""
    def log_message(self,*args):pass
    def respond(self,body,typ="application/json",code=200):
        payload=body if isinstance(body,bytes) else json.dumps(body,ensure_ascii=True).encode()
        self.send_response(code)
        self.send_header('Content-Type',typ)
        self.send_header('Content-Length',str(len(payload)))
        self.send_header('Cache-Control','no-store, private')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Security-Policy',POLICY)
        self.send_header('X-Frame-Options','DENY')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Cross-Origin-Resource-Policy','same-origin')
        self.send_header('Permissions-Policy','microphone=(), camera=(), geolocation=()')
        self.end_headers()
        self.wfile.write(payload)
    def dispatch(self):
        srv=self.server
        project=srv.studio
        path=self.path
        if self.headers.get("Host")!=srv.authority or self.headers.get("Origin","http://"+srv.authority)!="http://"+srv.authority:
            return self.respond({},code=403)
        if self.command=="GET" and path in STATIC:
            name,typ=STATIC[path]
            return self.respond((HERE/name).read_bytes(),typ)
        if (not secrets.compare_digest(self.headers.get("X-Shengjian","").encode("utf-8"),srv.cap)
            or self.headers.get('Sec-Fetch-Site','same-origin') not in ('same-origin','none')):
            return self.respond({},code=403)
        srv.last=time.monotonic()
        srv.leaving=None
        if self.command=="GET":
            if path=="/state":return self.respond(project.get_state())
            if path=="/job":return self.respond(project.status.copy())
            if path=="/ping":return self.respond({})
            if path.startswith("/audio/"):
                audio=project.audio(path)
                if audio is not None:return self.respond(audio,"audio/wav")
            return self.respond({},code=404)
        size=int(self.headers.get("Content-Length","0"))
        if self.headers.get('Transfer-Encoding') or size<0:
            return self.respond({},code=400)
        if path.startswith("/source/"):
            return self.respond(project.append(path[8:],self.rfile,size))
        if size>1024*1024 or self.headers.get_content_type()!="application/json":
            return self.respond({},code=400)
        data=json.loads(self.rfile.read(size))
        if not isinstance(data,dict):raise Problem("提交内容格式不正确。")
        if path in ("/install","/say","/enroll"):return self.respond(project.start(path[1:],data))
        if path=="/cancel":return self.respond(project.cancel())
        if path=="/select":return self.respond(project.select(data))
        if path=="/upload":return self.respond(project.new_upload(data))
        if path=="/sample":return self.respond(project.ref(data).with_suffix(".wav").read_bytes(),"audio/wav")
        if path=="/transcript":return self.respond({"text":project.ref(data).with_suffix(".txt").read_text("utf-8").strip()})
        if path=="/voice":return self.respond(project.voice_edit(data))
        if path=="/suggest":
            text=str(data["text"])
            if len(text)>16000:raise Problem("长稿请按段落断句。")
            output,n=suggest(text,read(speaker(data["speaker"])/"rhythm.json"))
            return self.respond(dict(text=output,count=n))
        if path=="/settings":return self.respond(rewrite.store(data))
        if path=="/forget":
            rewrite.forget()
            return self.respond(rewrite.settings())
        if path=="/rewrite":
            return self.respond({"text":rewrite.revise(data)})
        if path=="/leaving":
            srv.leaving=time.monotonic()
            return self.respond({})
        if path=="/close":
            srv.stopping.set()
            return self.respond({})
        return self.respond({},code=404)
    def do_GET(self):
        try:self.dispatch()
        except (ConnectionError,TimeoutError):pass
        except Problem as ex:self.respond({"error":str(ex)},code=400)
        except Exception as ex:self.respond({"error":"本机操作未完成。请检查输入后重试。"+type(ex).__name__},code=400)
    do_POST=do_GET

class Local(http.server.ThreadingHTTPServer):
    daemon_threads=True
    allow_reuse_address=False
    def handle_error(self,request,client_address):pass
    def get_request(self):
        sock,addr=super().get_request()
        sock.settimeout(60)
        return sock,addr

def serve():
    with tempfile.TemporaryDirectory(prefix="shengjian-") as directory:
        project=Studio(directory)
        with Local(("127.0.0.1",0),Handler) as srv:
            srv.authority="127.0.0.1:"+str(srv.server_port)
            srv.cap=secrets.token_hex(32).encode()
            srv.studio=project
            srv.last=time.monotonic()
            srv.leaving=None
            srv.stopping=threading.Event()
            srv.timeout=1.0
            if "--parent-pipe" in sys.argv:
                def parent():
                    try:sys.stdin.buffer.read()
                    finally:srv.stopping.set()
                threading.Thread(target=parent,daemon=True).start()
            print("http://"+srv.authority+"/#"+srv.cap.decode(),flush=True)
            try:
                while not srv.stopping.is_set():
                    srv.handle_request()
                    project.unload()
                    if "--parent-pipe" not in sys.argv:
                        if srv.leaving and time.monotonic()-srv.leaving>8:break
                        if not project.status["running"] and time.monotonic()-srv.last>180:break
            finally:
                project.close()

if __name__=="__main__":serve()
