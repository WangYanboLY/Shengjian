"""Offline protocol checks. The fake drafting endpoint never touches a paid API."""
import json
import os
from pathlib import Path
import threading
import tempfile
import sys
import unittest
import http.server
import http.client
import secrets
import hashlib
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"App"))
scratch=tempfile.TemporaryDirectory(prefix="shengjian-check-")
os.environ["SHENGJIAN_HOME"]=scratch.name
from core import Problem
import core,cadence
import rewrite,styles,serve
from projects import Studio

class DraftHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_POST(self):
        doc=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.request=(self.path,doc,self.headers.get("Authorization"))
        if doc["model"]=="redirect":
            self.send_response(307);self.send_header("Location","/forbidden");self.end_headers();return
        if doc["model"]=="denied":
            self.send_response(401);self.end_headers();return
        self.send_response(200);self.end_headers()
        self.wfile.write(json.dumps({"choices":[{"message":{"content":"明天 9 点，咱们在楼下见。"}}]}).encode())

class Tests(unittest.TestCase):
    def start(self,server):
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        return "127.0.0.1:"+str(server.server_port)
    def test_endpoint(self):
        self.assertEqual(rewrite.endpoint("https://example.org"),"https://example.org/v1/chat/completions")
        for x in ("http://example.org","https://example.org/bad?key=1","https://a@b.com","http://localhost.bad","file:///etc/passwd","https://a/x#b"):
            with self.assertRaises(Problem):rewrite.endpoint(x)
    def test_rewriting(self):
        server=http.server.HTTPServer(("127.0.0.1",0),DraftHandler)
        address="http://"+self.start(server)+"/v1/"
        token=secrets.token_hex(18)
        obj=dict(address=address,key=token,model="local",text="明天 9 点我们楼下见。",note="自然些",
                 sample="EXCLUDED SAMPLE",history="EXCLUDED HISTORY")
        self.assertIn("9",rewrite.revise(obj))
        path,data,header=server.request
        self.assertEqual(header,"Bearer "+token)
        self.assertEqual(path,"/v1/chat/completions")
        self.assertNotIn("EXCLUDED",json.dumps(data))
        self.assertNotIn(token,json.dumps(data))
        self.assertEqual(json.loads(data["messages"][1]["content"]),{"原稿":obj["text"]})
        for k in ("redirect","denied"):
            with self.assertRaises(Problem):rewrite.revise({**obj,"model":k})
            self.assertEqual(server.request[0],path)
        with self.assertRaises(Problem):rewrite.revise({**obj,"key":"","useSaved":True})
    def test_protected_window(self):
        studio=Studio(Path(scratch.name));self.addCleanup(studio.close)
        srv=serve.Local(("127.0.0.1",0),serve.Handler)
        srv.studio=studio;srv.cap=secrets.token_hex(16).encode()
        srv.authority=self.start(srv)
        conn=http.client.HTTPConnection(srv.authority)
        def check(headers):
            conn.request("GET","/job",headers=headers)
            res=conn.getresponse();res.read();return res.status
        auth={"X-Shengjian":srv.cap.decode()}
        self.assertEqual(check({}),403)
        self.assertEqual(check({**auth,"Host":"attacker.invalid"}),403)
        self.assertEqual(check({**auth,"Origin":"https://attacker.invalid"}),403)
        self.assertEqual(check(auth),200)
        conn.close()
    def test_styles(self):
        for p in styles.DEFAULTS:self.assertEqual(styles.style(p),p)
        text="我先去巷子里的书店然后去你家里拿那几本书。"
        edited,n=styles.suggest(text,{})
        self.assertIn("｜然后",edited);self.assertEqual(n,1)
        self.assertEqual(styles.suggest(edited,{}),(edited,0))
        self.assertEqual(styles.suggest("【"+text+"】",{})[1],0)
        with self.assertRaises(Problem):styles.style({"ref":"../voice"})

    def test_two_takes(self):
        with tempfile.TemporaryDirectory(dir=scratch.name) as directory:
            studio=Studio(directory)
            for k in "abc":
                take={"id":k*24,"speaker":"1" if k=="b" else "2"}
                (studio.output/(take["id"]+".wav")).write_bytes(k.encode())
                studio.remember_audio(take)
            self.assertIsNone(studio.audio("/audio/"+"a"*24))
            self.assertEqual(studio.audio("/audio/"+"b"*24),b"b")
            self.assertEqual(studio.audio("/audio/"+"c"*24),b"c")
            self.assertIsNone(studio.audio("/audio/../../file"))
            self.assertEqual(len(list(studio.output.glob("*.wav"))),2)
            studio.forget_audio("2")
            self.assertEqual(studio.render["speaker"],"1")
            self.assertIsNone(studio.previous)
            self.assertEqual(len(list(studio.output.glob("*.wav"))),1)
            studio.close()

    def test_upload(self):
        from unittest.mock import patch
        from io import BytesIO
        with tempfile.TemporaryDirectory(dir=scratch.name) as directory, patch("projects.ready",return_value=True):
            studio=Studio(directory)
            with self.assertRaises(Problem):studio.new_upload(dict(name="A",count=1,consent=False))
            tag=studio.new_upload(dict(name="A",count=2,consent=True))["tag"]
            self.assertTrue(studio.upload["quiet"])
            with self.assertRaises(Problem):studio.append("no",BytesIO(b"1"),1)
            studio.append(tag,BytesIO(b"1"),1)
            with self.assertRaises(Problem):studio.start("enroll",{"tag":tag})
            path=studio.upload["path"];studio.cancel()
            self.assertFalse(path.exists())
            self.assertIsNone(studio.upload)
            self.assertEqual(core.limit_math({})["OMP_NUM_THREADS"],"1")
            with patch.dict(os.environ,SHENGJIAN_THREADS="1"):self.assertEqual(core.threads(4),1)
            with patch.dict(os.environ,SHENGJIAN_THREADS="0"):self.assertEqual(core.threads(4),1)
            studio.close()

    def test_join_same_recording(self):
        rows=[dict(sequence=0,plain="我再考虑一下",cues={})]
        for i in range(1,5):
            rows.append(dict(sequence=i,connected=True,join=.4,plain="然后再想一下",cues={}))
        summary=cadence.patterns(rows)
        self.assertEqual(summary["gaps"],4)
        self.assertEqual(summary["before"]["然后"]["count"],4)
        self.assertEqual(summary["after"]["一下"]["median"],.4)
        self.assertEqual(cadence.patterns(rows[::2])["gaps"],0)
        self.assertEqual(cadence.patterns([{**r,"connected":False} for r in rows])["gaps"],0)
        self.assertNotIn("我再考虑",json.dumps(summary,ensure_ascii=False))

    def test_speech_context(self):
        profile=dict(contours=cadence.contours([dict(plain=t,end=d,pace=5,base=[120,140,150])
                     for t,d in ([("可以吗",2)]*9+[("行不行",-1)]*3+[("可以了",-2)]*6)]))
        self.assertEqual(cadence.aim(profile,"咱们明天就出发吗？")["ending"],2)
        self.assertEqual(cadence.aim(profile,"这件事说好了。")["ending"],-2)
        self.assertEqual(cadence.aim({},"好不好"),{})
        self.assertIsNone(cadence.propose("刚才突然"[:-1],"然后退",{},.1))
        self.assertIsNone(cadence.propose("街边的酒吧","台前",{"after":{"吧":{"count":10,"pauses":10,"median":.3}}},.02))

    def test_manifest(self):
        from urllib.parse import urlsplit
        assets=core.SPEC["models"]
        for item in [w for p in core.SPEC["wheels"] for w in p["wheels"]]+[
            w for catalog in assets.values() for w in catalog.values()]+core.read(core.HERE/"windows.json"):
            url=urlsplit(item["url"])
            self.assertEqual(url.scheme,"https")
            self.assertFalse(url.query or url.username or url.password or url.fragment)
            self.assertRegex(item["sha256"],"^[0-9a-f]{64}$")
            self.assertGreater(item["size"],0)
        for pack in core.SPEC["wheels"]:
            levels={w["minOS"] for w in pack["wheels"]}
            self.assertIn(15,levels)
            if pack["package"] in core.SPEC["common"]:self.assertIn(0,levels)

if __name__=="__main__":
    try:unittest.main(verbosity=2)
    finally:scratch.cleanup()
