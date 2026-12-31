"""Enrollment: local audio -> small reference library and robust prosody statistics.

Only the selected reference excerpts, their editable transcripts and aggregate
statistics survive the job. A source long recording never becomes a model weight.
"""
from pathlib import Path
import dataclasses
import math
import os
import re
import sys
import wave

sys.path.insert(0,str(Path(__file__).resolve().parent))
from cadence import BEFORE as LEFT, AFTER as RIGHT, QUESTION, contours, patterns
from core import MODEL_DIR, ROOT, Problem, event, offline, save, write, read, threads
offline()
if __name__=="__main__" and threads(5)==1 and hasattr(os,"nice"):
    try: os.nice(14)
    except OSError: pass

import av
import numpy as np
import parselmouth as pm
from scipy.signal import butter, resample_poly, sosfiltfilt
import sherpa_onnx as so

HZ=16000
CHINESE=re.compile(r"[\u3400-\u9fff]")
PRIVATE=re.compile(r"[\d@]|密码|口令|验证码|身份证|账号|密钥|手机号|银行卡|住址|邮箱|街道|网址|电话号")
def median(items, fallback):
    return float(np.median(items)) if len(items) else fallback
def bound(n,a,b):
    return round(float(np.clip(n,a,b)),3)

def decode(path):
    """Read in bounded chunks. A file-like input prevents treating filenames as URLs."""
    try:
        with Path(path).open('rb') as source, av.open(source,mode="r",
                options={"protocol_whitelist":"pipe","format_whitelist":"mov,mp4,m4a,3gp,3g2,mj2,wav,mp3,flac,aac,ogg,aiff,matroska,webm,caf"}) as container:
            if not container.streams.audio:raise Problem("文件里没有音轨。")
            container.streams.audio[0].thread_count=threads(2)
            converter=av.AudioResampler(format="s16",layout="mono",rate=HZ)
            parts=[];size=0
            for frame in container.decode(audio=0):
                for dst in converter.resample(frame):
                    x=dst.to_ndarray().reshape(-1)
                    size+=len(x);parts.append(x)
                if size>=HZ*120:
                    yield np.concatenate(parts).astype(np.float32)/32768
                    size=0;parts=[]
            for dst in converter.resample(None):
                parts.append(dst.to_ndarray().reshape(-1))
            if parts:yield np.concatenate(parts).astype(np.float32)/32768
    except Problem:
        raise
    except Exception:
        raise Problem("无法读取录音。请选择普通的 WAV、M4A、MP3、AAC、AIFF、FLAC 或 OGG 文件。") from None

def energy(x):
    f=x[:len(x)//160*160].reshape(-1,160)
    return 20*np.log10(f.std(1)+1e-8)

def split(x):
    if len(x)<HZ*2:return
    if len(x)<=HZ*11.8:
        yield x
        return
    e=energy(x)
    smooth=np.convolve(e,np.ones(11)/11,mode="same")
    pos=0
    while len(e)-pos>1120:
        lo=pos+510
        hi=min(pos+1090,len(e)-110)
        candidates=np.arange(lo,hi)
        scores=smooth[candidates]+.026*np.abs(candidates-pos-785)
        best=int(candidates[scores.argmin()])
        yield x[pos*160:best*160]
        pos=best
    if len(e)-pos>=275:yield x[pos*160:]

def tracker():
    model=MODEL_DIR/"SenseVoiceSmall"
    return so.OfflineRecognizer.from_sense_voice(
        model=str(model/"model.int8.onnx"),tokens=str(model/"tokens.txt"),
        num_threads=threads(5),language="zh",use_itn=False,debug=False)

@dataclasses.dataclass
class Candidate:
    audio: object
    words: str
    voice: dict
    quality: float
    question: bool

def measure(x,recognizer):
    """Reject clipping, long silences, weak pitch evidence and unreliable transcripts."""
    if len(x)<HZ*2.5 or np.mean(np.abs(x)>.997)>.02:return
    e=energy(x)
    low,hi=np.percentile(e,[8,92])
    if hi<-55 or hi-low<9:return
    threshold=max(hi-28,min(low+7,hi-14))
    active=np.flatnonzero(e>threshold)
    if len(active)<170:return
    a,b=int(active[0]),int(active[-1])
    if b-a<245:return
    coverage=len(active)/(b-a+1)
    if coverage<.43:return
    pauses=[((i+1)/100,j/100,(j-i-1)/100) for i,j in zip(active,active[1:]) if j-i>=14]
    voiced=(b-a+1)/100-sum(float(g) for _,_,g in pauses)
    signal=x.astype(np.float32,copy=False)
    st=recognizer.create_stream()
    st.accept_waveform(HZ,signal);recognizer.decode_stream(st)
    toks,clocks=list(st.result.tokens),list(st.result.timestamps)
    chars=[(c,float(t)) for c,t in zip(toks,clocks) if CHINESE.fullmatch(c)]
    n=len(chars)
    if n<7 or n<.75*sum(any(c.isalnum() for c in tok) for tok in toks):return
    pace=n/max(.1,voiced)
    if not 1.9<pace<9.5:return
    pitch=pm.Sound(signal,HZ).to_pitch_ac(time_step=.01,pitch_floor=65,pitch_ceiling=440)
    f=pitch.selected_array['frequency'].copy()
    ft=pitch.xs()
    valid=f[(f>65)&(f<430)]
    if len(valid)<.235*(b-a):return
    center=np.median(valid)
    f[(f<max(65,center*.60))|(f>min(430,center*1.85))]=0
    if np.count_nonzero(f)<.21*(b-a):return
    baseline=np.percentile(f[f>0],[15,50,85])
    periods=[]
    for (_,t),(_,until) in zip(chars,chars[1:]):
        if not .075<=until-t<=.42:continue
        ix=(ft>=t-.016)&(ft<until-.016)&(f>0)
        v=e[max(0,round((t-.016)*100)):round((until-.016)*100)]
        if ix.sum()<3 or not len(v):continue
        periods.append([np.percentile(f[ix],70),np.percentile(v,80),until-t])
    if len(periods)<4:return
    periods=np.asarray(periods)
    lift=12*np.log2(np.percentile(periods[:,0],75)/np.median(periods[:,0]))
    gain=np.percentile(periods[:,1],75)-np.median(periods[:,1])
    hold=np.percentile(periods[:,2],75)/np.median(periods[:,2])
    last=f[(ft>=b/100-.28)&(f>0)]
    prior=f[(ft>=b/100-.68)&(ft<b/100-.28)&(f>0)]
    end_st=12*math.log2(float(np.median(last)/np.median(prior))) if len(last)>4 and len(prior)>4 else 0.
    ts=np.array([t for _,t in chars])
    phrase=''.join(c for c,_ in chars)
    positions={}
    gaps=[]
    for i,j,d in pauses:
        if i-a/100<.165 or b/100-j<.165 or not .13<=d<=1.2:continue
        gaps.append(float(d))
        k=int(np.argmin(abs(ts-j)))
        if k and abs(ts[k]-j)<.17 and ts[k-1]<(i+j)/2:
            positions[k]=float(d)
    stats=dict(span=(b-a+1)/100,n=n,pace=pace,base=baseline.tolist(),head=float(lift),
               gain=float(gain),hold=float(hold),pauses=gaps,end=float(end_st),
               cues=positions,plain=phrase,lead=a/100,tail=(len(e)-b-1)/100)
    # Keep Latin/numeric material out of prompts even if ASR found enough Mandarin
    # for usable timing statistics. Do not retain full recognized utterances.
    candidate=None
    if n>=9 and (b-a)<=1130 and not PRIVATE.search(st.result.text) and not re.search("[A-Za-z]",st.result.text):
        question=bool(QUESTION.search(phrase))
        words=''.join(('，' if positions.get(k,0)>.205 else '')+c for k,c in enumerate(phrase))
        words+='？' if question else '。'
        quality=(min(47,hi-low)*.47+15*coverage-12*max([0]+gaps)
                 -abs(hi+20)*.19-abs((b-a)/100-6.8)*.95-abs(n/(voiced+.05)-5.1)*1.7
                 -15*int(low>-37)-12*int(e[0]>threshold)-12*int(e[-1]>threshold)
                 -25*int(abs(ts[-1]-b/100)>.72))
        y=signal[max(0,a*160-1300):min(len(signal),b*160+2000)].copy()
        candidate=Candidate(y,words,dict(f0=float(baseline[1]),span=12*math.log2(baseline[2]/baseline[0]),
                 pace=pace,ending=float(end_st),length=n),float(quality),question)
    return stats,candidate

def combine_stats(rows):
    gaps=[p for r in rows for p in r['pauses']]
    for prev,cur in zip(rows,rows[1:]):
        if cur.get("join") and cur["sequence"]==prev["sequence"]+1:
            gaps.append(cur["join"])
    quick=[p for p in gaps if p<.35];long=[p for p in gaps if p>=.35]
    return dict(sample_count=len(rows),total_seconds=round(sum(r['span'] for r in rows),2),
          transcribed_syllables=sum(r['n'] for r in rows),pause_count=len(gaps),
          short=round(bound(median(quick,.19),.14,.30),2),
          long=round(bound(median(long,.47),.37,.76),2),cutoff_sec=.35,
          observed_short=len(quick),observed_long=len(long),
          char_rate=round(median([q['pace'] for q in rows],5),2),
          f0_hz=np.round(np.median([q['base'] for q in rows],axis=0),2).tolist(),
          local_pitch_upper_quartile_st=bound(median([q['head'] for q in rows],1.6),.95,2.25),
          local_level_upper_quartile_db=bound(median([q['gain'] for q in rows],2),1.15,3.3),
          local_duration_upper_quartile_ratio=bound(median([q['hold'] for q in rows],1.25),1.14,1.44),
          boundaries=patterns(rows),contours=contours(rows))

def reference(c, folder, name):
    x=sosfiltfilt(butter(3,56,'highpass',fs=HZ,output='sos'),c.audio)
    y=resample_poly(x,3,2)
    y*=min(.8/np.max(abs(y)),.115/max(1e-5,y.std()))
    y[:500]*=np.linspace(0,1,500)**2
    y[-700:]*=np.linspace(1,0,700)**2
    with wave.open(str(folder/(name+'.wav')),'wb') as w:
        w.setparams((1,2,24000,0,'NONE','not compressed'))
        w.writeframes(np.round(y*32767).astype('<i2').tobytes())
    write(folder/(name+'.txt'), (c.words+"\n").encode('utf8'))
    return dict(key=name,seconds=round(len(y)/24000,2),question=c.question,
                quality=round(c.quality,3),**{k:round(v,3) for k,v in c.voice.items()})

class Collection:
    def __init__(self):
        self.rec=tracker()
        self.rows=[]
        self.bank=[]
        self.seen=set()
        self.duration=0.
        self.sequence=0
    def add(self,x,continued=False):
        self.duration+=len(x)/HZ
        for piece in split(x):
            self.sequence+=1
            result=measure(piece,self.rec)
            if not result:
                continued=False
                continue
            stats,candidate=result
            stats["sequence"]=self.sequence
            if continued and self.rows:
                prev=self.rows[-1]
                # Cutting on silence must not erase a natural pause. Only join
                # adjacent accepted windows from the same original recording.
                if prev["sequence"]+1==self.sequence:
                    gap=round(prev["tail"]+stats["lead"],2)
                    if gap<=1.2:
                        stats["connected"]=True
                        if gap>=.13:stats["join"]=gap
            continued=True
            self.rows.append(stats)
            if not candidate or candidate.words in self.seen:continue
            self.seen.add(candidate.words)
            self.bank.append(candidate)
            if len(self.bank)>360:
                self.bank.sort(key=lambda q:q.quality,reverse=True)
                self.bank=self.bank[:275]
    def finish(self,folder):
        if self.duration<25:raise Problem("录音较短，请至少提供半分钟的独白。约十分钟通常更稳定。")
        if len(self.rows)<2 or len(self.bank)<1:
            raise Problem("没有找到足够清楚的中文独白。试试单人、没有配乐、说话连续的录音。")
        center=np.median([r['base'][1] for r in self.rows])
        typical=[r for r in self.rows if abs(math.log2(r['base'][1]/center))<.36]
        profile=combine_stats(typical if len(typical)>=2 else self.rows)
        profile['source_seconds']=round(self.duration,2)
        f0=profile['f0_hz'][1]
        bank=[q for q in self.bank if abs(math.log2(q.voice['f0']/f0))<.29] or self.bank
        # Prefer a complete utterance with enough phonetic context; retain a
        # short fallback when the material contains only brief utterances.
        longer=[c for c in bank if len(c.audio)>=HZ*4 and c.voice["length"]>=13]
        if len(longer)>=2:bank=longer
        speed=profile['char_rate']
        def score(c,mode):
            v=c.voice
            bias=12*math.log2(v['f0']/f0)
            return c.quality-abs(bias-(1.15 if mode=='bright' else 0))*1.9-abs(v['pace']-speed)*.8+(
                    min(v['span'],10)*.74 if mode=='bright' else -max(0,v['span']-7)*.8)
        a=max(bank,key=lambda c:score(c,'casual'))
        b=max([c for c in bank if c is not a] or [a],key=lambda c:score(c,'bright'))
        folder.mkdir(mode=0o700,parents=True,exist_ok=True)
        refs=[reference(a,folder,'casual'), reference(b,folder,'bright')]
        used={a.words,b.words}
        keep=max(2,min(20,2+len(bank)//10))
        choices=sorted(bank,key=lambda c:-c.quality)
        floor=choices[0].quality-10
        # Cover question/statement, pace, pitch span and length, subject to clarity.
        while len(refs)<keep:
            remaining=[c for c in choices if c.words not in used and c.quality>=floor]
            if not remaining:break
            def diversity(c):
                v=c.voice
                nearest=min(2.25*(c.question!=r['question'])+min(abs(v['pace']-r['pace']),2)
                    +min(abs(v['span']-r['span'])/3,2)+min(abs(v['ending']-r['ending'])/4,2)
                    +min(abs(v['length']-r['length'])/20,1) for r in refs)
                return c.quality+nearest*2.4
            chosen=max(remaining,key=diversity)
            refs.append(reference(chosen,folder,'ref%02d'%len(refs)))
            used.add(chosen.words)
        profile['reference_count']=len({x['key'] for x in refs}) if a is not b else 1
        profile['bank_count']=len(bank)
        save(folder/'pool.json',refs)
        save(folder/'rhythm.json',profile)
        return profile

def main():
    event("progress",message="正在读取本机录音",fraction=.01)
    source=Path.cwd()/"input"
    files=sorted(p for p in source.iterdir() if p.is_file() and not p.is_symlink())
    if not files:raise Problem("请先选择录音。")
    collect=Collection()
    total=sum(max(1,p.stat().st_size) for p in files);done=0
    for idx,f in enumerate(files):
        n=max(1,f.stat().st_size)
        for j,x in enumerate(decode(f)):
            for k,piece in enumerate(split(x)):
                collect.add(piece,continued=k>0)
                if k%3==0:
                    part=min(.95,(j*120+(k+1)*8)/max(30,n/16000))
                    event("progress",message=f"正在分析第 {idx+1} / {len(files)} 条录音",
                            fraction=.04+.87*(done+n*part)/total,
                            detail="已分析 %d 秒，找到 %d 段可用口述"%(collect.duration,len(collect.rows)))
        done+=n
    event("progress",message="正在整理声音和停顿习惯",fraction=.94)
    info=collect.finish(Path.cwd()/'created')
    event("done",fraction=1,samples=info['sample_count'],count=info['reference_count'])

if __name__=='__main__':
    try:main()
    except Problem as exc:
        event("error",message=str(exc));sys.exit(1)
    except Exception as exc:
        event("error",message="没有完成分析。请检查录音格式和本机组件。"+type(exc).__name__);sys.exit(1)
