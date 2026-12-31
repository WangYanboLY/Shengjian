"""A local read-aloud score. Prefix the reader with a plain transcript, then align its output."""
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import unicodedata

from core import ROOT as HOME, BACKEND, Problem, threads
# Neutral defaults are also used by the deterministic audio tests.
PROFILE=dict(short=.20,long=.50,local_pitch_upper_quartile_st=1.6,
             local_level_upper_quartile_db=2.,local_duration_upper_quartile_ratio=1.3,
             f0_hz=[100,130,166])
SHORT=.20
LONG=.50
RATE=24000
ALIGNER=None

def configure(profile,scale):
    global PROFILE,SHORT,LONG
    PROFILE=profile
    SHORT=round(max(.12,profile["short"]*scale),3)
    LONG=round(max(SHORT+.09,profile["long"]*scale),3)

@dataclass
class Phrase:
    spoken: str
    pause: float
    accents: list
    force: bool = False
    paragraph: bool = False
    rests: list = field(default_factory=list)

def tokenize(text):
    # Positions follow Chinese/English tokenization in the local forced aligner.
    return list(re.finditer(r"[\u3400-\u9fff\uf900-\ufaff]|[^\W_\u3400-\u9fff\uf900-\ufaff]+(?:'[^\W_\u3400-\u9fff\uf900-\ufaff]+)*", text))

def parse_piece(txt):
    ranges = []
    clean = []
    start = None
    for c in txt:
        if c == '【':
            if start is not None:
                raise Problem('重读标记不能嵌套，请检查【】。')
            start = len(clean)
        elif c == '】':
            if start is None or start >= len(clean):
                raise Problem('请将要强调的字词放在一对【】中。')
            ranges.append((start,len(clean)))
            start = None
        else:
            clean.append(c)
    if start is not None:
        raise Problem('请在同一段中用【】标出完整的重读词。')
    plain = ''.join(clean)
    if any(not any(c.isalnum() for c in plain[a:b]) for a,b in ranges):
        raise Problem('重读标记中需要有文字。')
    return plain, ranges

def split_text(text, limit=64):
    if not isinstance(text,str) or not any(c.isalnum() for c in text):
        raise Problem('请输入要朗读的文字。')
    if '<|' in text or '|>' in text:
        raise Problem('请移除文中的模型控制标记。')
    text = unicodedata.normalize('NFC', text).replace('\r\n', '\n').replace('\r', '\n')
    text = re.sub(r'[\u200b\ufeff\x00-\x08\x0b\x0c\x0e-\x1f]', '', text)
    result = []
    # A manual pause is a target for the silence between the two actual phrases.
    for raw in re.split(r'([｜‖\n]+)',text):
        if not raw.strip(' \t'): continue
        if raw[0] in '｜‖\n':
            if result:
                gap = LONG if ('‖' in raw or '\n' in raw or raw.count('｜')>1) else SHORT
                result[-1].pause = max(gap,result[-1].pause) if result[-1].force else gap
                result[-1].force = True
                result[-1].paragraph |= '\n' in raw
            continue
        raw=' '.join(raw.split())
        utter,accents=parse_piece(raw)
        if not any(c.isalnum() for c in utter):continue
        cursor=0
        while cursor<len(utter):
            cut=len(utter)
            last=cursor+limit
            if cut>last:
                lo=cursor+limit//3
                def valid(n):
                    return all(not a<n<b for a,b in accents)
                for pattern in [r'(?:[。！？!?；;…]+|[.](?!\d))[”’」』）)]*',r'[：，、,:—](?!\d)',r'\s+']:
                    pts=[m.end() for m in re.compile(pattern).finditer(utter,cursor,last+1) if lo <= m.end() <= last and valid(m.end())]
                    if pts:
                        cut=pts[-1]
                        break
                else:
                    cut=last
                    for a,b in accents:
                        if a<cut<b:cut=a if a>cursor else min(b,cut)
                    if cut==last:
                        possible=[n for n in range(cut,lo,-1) if valid(n) and not (utter[n-1].isascii() and utter[n-1].isalnum() and utter[n].isascii() and utter[n].isalnum())]
                        if possible: cut=possible[0]
                while cut<len(utter) and utter[cut] in '。！？!?；;，,、….”’」』）)':
                    cut+=1
            bit=utter[cursor:cut]
            stripped=bit.strip()
            begin=cursor+len(bit)-len(bit.lstrip())
            cursor=cut
            if not any(c.isalnum() for c in bit):
                continue
            spans=[(max(0,a-begin),min(len(stripped),b-begin)) for a,b in accents if a<cut and b>begin]
            end=cursor>=len(utter)
            pause=(LONG if end else (.5*(SHORT+LONG) if stripped[-1] in '。？！?!；;”」』.' else SHORT))
            if stripped[-1].isalnum() and not end:stripped+='，'
            result.append(Phrase(stripped,pause,spans))
    if not result:raise Problem('没有可朗读的文字。')
    for p in result:
        if p.spoken[-1].isalnum():
            # A one-character response standing alone (e.g. 好 or 行) needs
            # a complete utterance cue in case separate synthesis is necessary.
            reply=len(p.spoken)==1 and '\u3400'<=p.spoken<='\u9fff'
            p.spoken += '，' if p.force and not (p.paragraph or reply) else '。'
    return result

def sentence_groups(phrases,limit=64):
    # Keep a marked sentence in one take wherever possible. Both pause lengths
    # have the same textual context, so edits only change the silence.
    groups=[]
    for p in phrases:
        if (groups and groups[-1][-1].force and not groups[-1][-1].paragraph
               and len(p.spoken)+sum(len(q.spoken) for q in groups[-1])<=limit):
            groups[-1].append(p)
        else:
            groups.append([p])
    return groups

def combine(parts):
    if len(parts)==1:return parts[0]
    p=Phrase('',parts[-1].pause,[],parts[-1].force,parts[-1].paragraph)
    for j,sub in enumerate(parts):
        offset=len(p.spoken)
        p.spoken+=sub.spoken
        p.accents.extend((a+offset,b+offset) for a,b in sub.accents)
        if j+1<len(parts):p.rests.append((len(p.spoken),sub.pause))
    return p

def cpu_times(x,phrase):
    from difflib import SequenceMatcher
    from types import SimpleNamespace
    from scipy.signal import resample_poly
    import numpy as np
    global ALIGNER
    if ALIGNER is None:
        import sherpa_onnx as so
        model=HOME/"Models"/"SenseVoiceSmall"
        ALIGNER=so.OfflineRecognizer.from_sense_voice(model=str(model/"model.int8.onnx"),
                  tokens=str(model/"tokens.txt"),num_threads=threads(4),language="zh",use_itn=False)
    stream=ALIGNER.create_stream()
    stream.accept_waveform(16000,resample_poly(x,2,3).astype("f"))
    ALIGNER.decode_stream(stream)
    tokens=tokenize(phrase.spoken)
    text=[x.group().lower() for x in tokens]
    rec=[(s.lower(),float(t)) for s,t in zip(stream.result.tokens,stream.result.timestamps) if s.isalnum()]
    matched={}
    for block in SequenceMatcher(a=text,b=[s for s,t in rec],autojunk=False).get_matching_blocks():
        for k in range(block.size):matched[k+block.a]=rec[k+block.b][1]
    if len(matched)<max(1,len(tokens)*.5):
        raise Problem("重读定位把握不足，请缩短句子或只标中文词语。")
    for a,b in phrase.accents:
        chosen=[i for i,t in enumerate(tokens) if t.start()<b and t.end()>a]
        if not any(j in matched for j in chosen):
            raise Problem("这次没有定位到重读词，试试选取相邻三个字。")
    duration=len(x)/RATE
    points=sorted(matched.items())+[(len(tokens),duration)]
    if points[0][0]>0:points.insert(0,(0,.02))
    start=np.interp(np.arange(len(tokens)+1),*[list(z) for z in zip(*points)])
    spans=[]
    for a,b in zip(start,start[1:]):
        spans.append(SimpleNamespace(start_time=max(0,a-.025),end_time=min(b-.015,a+.265)))
    return tokens,spans

def alignment(x,phrase):
    global ALIGNER
    from scipy.signal import resample_poly
    if BACKEND=='cpu':return cpu_times(x,phrase)
    if ALIGNER is None:
        from mlx_audio.stt.utils import load_model
        folder=HOME/'Models'/'Qwen3-ForcedAligner-0.6B-8bit'
        if not (folder/'model.safetensors').exists():
            raise Problem('未找到重读定位模型。移除【】仍可正常生成语音。')
        ALIGNER=load_model(str(folder))
    spans=ALIGNER.generate(audio=resample_poly(x,2,3),text=phrase.spoken,language='Chinese')
    tokens=tokenize(phrase.spoken)
    # Use native text alignment. Fail explicitly rather than stressing the wrong word.
    if len(tokens)!=len(spans) or any(t.group(0).casefold()!=s.text.casefold() for t,s in zip(tokens,spans)):
        raise Problem('没有准确定位到重读词。请尝试只标注中文，或将这句话单独成段。')
    return tokens,spans

def ranges_for(x,phrase,aligned=None):
    tokens,spans=aligned if aligned is not None else alignment(x,phrase)
    marks=[]
    for a,b in phrase.accents:
        chosen=[j for j,m in enumerate(tokens) if m.end()>a and m.start()<b]
        if not chosen:raise Problem('请在【】内选择完整字词。')
        i,j=chosen[0],chosen[-1]
        left,right=spans[i].start_time,spans[j].end_time
        if right-left<.075:
            mid=(left+right)/2
            left=max(.0,mid-.06)
            right=min(len(x)/RATE,mid+.085)
        if right<=left or left>=len(x)/RATE or right-left>max(.86,len(chosen)*.65):
            raise Problem('这次重读位置不清晰。请缩短句子或改选相邻的两个字。')
        if marks and left-marks[-1][1]<.065:
            marks[-1]=(marks[-1][0],right)
        else:marks.append((left,right))
    return marks

def strengthen(x,ranges,warp=None,shift=0.,expression=1.,focus=1.):
    import numpy as np
    import parselmouth as pm
    from parselmouth.praat import call
    if not ranges and shift==0 and expression==1:return x
    # These measurements bound a gentle edit. They are proxies for prominence,
    # not labels of semantic stress. Apply a bell-like register lift, retaining
    # the pitch contour of the lexically toned syllables.
    up=min(2.1, PROFILE['local_pitch_upper_quartile_st'])
    db=min(2.7, PROFILE['local_level_upper_quartile_db'])
    stretch=min(.20, (PROFILE['local_duration_upper_quartile_ratio']-1)*.57)
    up*=focus
    db*=focus
    stretch*=focus
    sound=pm.Sound(x,RATE)
    anchor=PROFILE["f0_hz"][1]
    m=call(sound,"To Manipulation",.01,max(60.,min(115.,anchor*.53)),max(270.,min(520.,anchor*2.22)))
    pitch=call(m,"Extract pitch tier")
    n=call(pitch,"Get number of points")
    ts=np.linspace(0,len(x)/RATE,round(len(x)/RATE/.008)+1)
    mask=np.zeros_like(ts)
    for lo,hi in ranges:
        fade=min(.093,(hi-lo)*.38)
        rise=np.clip((ts-lo+.02)/(fade+.02),0,1)
        fall=np.clip((hi-ts+.02)/(fade+.02),0,1)
        mask=np.maximum(mask, np.sin(.5*np.pi*np.minimum(rise,fall))**2)
    times=np.array([call(pitch,'Get time from index',j) for j in range(1,n+1)])
    values=np.array([call(pitch,'Get value at index',j) for j in range(1,n+1)])
    if len(times)==0:return x
    delta=np.interp(times,ts,mask)
    # Scale the slow pitch envelope. Do not invert syllable tone movements.
    center=float(np.median(values))
    from scipy.ndimage import gaussian_filter1d
    slow=gaussian_filter1d(12*np.log2(values/center),sigma=10,mode='nearest').clip(-5,5)
    newp=call('Create PitchTier','focus',0.,sound.xmax)
    for t,f0,bump,phrase_st in zip(times,values,delta,slow):
        f1=f0*2**((up*bump+shift+phrase_st*(expression-1))/12)
        call(newp,'Add point',float(t),float(f1))
    call([m,newp],'Replace pitch tier')
    dur=call(m,'Extract duration tier')
    rates=1.+stretch*mask
    for t,r in zip(ts,rates):
        call(dur,'Add point',float(t),float(r))
    call([m,dur],'Replace duration tier')
    stretched=call(m,'Get resynthesis (overlap-add)').values[0].astype(np.float32)
    after=np.r_[0,np.cumsum(.5*(rates[1:]+rates[:-1])*np.diff(ts))]
    if warp is not None:
        warp.extend([ts,after])
    curve=np.interp(np.arange(len(stretched))/RATE,after,mask)
    return (stretched*10**(curve*db/20.)).astype(np.float32)

class Separate(Exception):
    """A marked boundary has no safe valley. Read its clauses separately."""

def quiet_boundaries(x,phrase,aligned,warp=()):
    """Find a quiet interval *between* the aligned words. Leave continuous speech intact."""
    if not phrase.rests:return []
    import numpy as np
    words,times=aligned
    dx=RATE//200
    blocks=x[:len(x)//dx*dx].reshape((-1,dx))
    if not len(blocks):raise Separate()
    env=blocks.std(1)
    # Ignore isolated sub-10ms peaks in low-level room sound.
    env=np.median(np.lib.stride_tricks.sliding_window_view(np.pad(env,2,mode='edge'),5),axis=1)
    level=np.quantile(env,.93)
    if level<=1.e-6:raise Separate()
    active=np.flatnonzero(env>max(1.e-5,.079*level))
    valleys=[((a+1)/200,b/200) for a,b in zip(active,active[1:]) if b-a>=8]
    spans=[]
    for position,target in phrase.rests:
        k=next((j for j,w in enumerate(words) if w.start()>=position),None)
        if not k:raise Separate()
        t1,t2=times[k-1].end_time,times[k].start_time
        if warp:
            t1,t2=np.interp([t1,t2],*warp)
        mid=(t1+t2)/2
        # Do not cut an adjacent closure where the target syllables touch.
        possible=[]
        for a,b in valleys:
            if a>mid+.074 or b<mid-.074:continue
            if a>t2+.055 or b<t1-.055 or (spans and a<=spans[-1][1]+.045):continue
            if abs((a+b)/2-mid)>.135 or b-a<.035:continue
            if a<t1-.165 or b>t2+.18:continue
            possible.append((abs(mid-(a+b)/2)-.12*min(b-a,.40),a,b))
        if not possible:raise Separate()
        _,a,b=min(possible)
        spans.append((a,b,target))
    return spans

def set_pauses(samples, marks, speed=1., offset=0):
    """Keep a soft edge on either side of each gap. All voiced audio is copied."""
    if not marks:return samples
    import numpy as np
    output=[]
    i=0
    for left,right,target in marks:
        a=round((left*RATE-offset)/speed)
        b=round((right*RATE-offset)/speed)
        # Protect fricatives and any trace of a final consonant.
        keep=min(round(.051*RATE), (b-a)//3)
        start,end=a+keep,b-keep
        pad=round(target*RATE)-2*keep
        ramp=min(round(RATE*.013), keep)
        if start<=i+ramp or end>=len(samples)-ramp or ramp<=0 or pad<0:raise Separate()
        piece=samples[i:start].copy()
        piece[-ramp:]*=np.cos(np.linspace(0,np.pi/2,ramp))**2
        output.extend([piece, np.zeros(pad,dtype=samples.dtype)])
        first=samples[end:end+ramp].copy()
        first*=np.sin(np.linspace(0,np.pi/2,ramp))**2
        output.append(first)
        i=end+ramp
    output.append(samples[i:])
    return np.concatenate(output)
