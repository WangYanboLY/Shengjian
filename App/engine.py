"""On-device reader. One JSON object per line, plain text only, no web server."""
import json
import os
from pathlib import Path
import re
import secrets
import sys
import time
import wave

os.umask(0o077)
sys.path.insert(0, str(Path(__file__).resolve().parent))
from core import ROOT, BACKEND, speaker, read, offline, threads
from styles import select, style
from prosody import configure
MODEL = ROOT / 'Models' / 'Qwen3-TTS-12Hz-1.7B-Base-8bit'
RATE = 24000
SESSION = Path.cwd().resolve()
os.environ.update(
    HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1',
    DO_NOT_TRACK='1', TOKENIZERS_PARALLELISM='false', HF_HOME=str(SESSION / 'hf'),
    XDG_CACHE_HOME=str(SESSION / 'cache'), TMPDIR=str(SESSION),
    NUMBA_CACHE_DIR=str(SESSION / 'numba'), MPLCONFIGDIR=str(SESSION / 'mpl'),
)

offline()

from prosody import (Problem, Separate, split_text, ranges_for, strengthen,
                     sentence_groups, combine, alignment, quiet_boundaries, set_pauses)

# Retain only the previous unprocessed rendition in this process. A change of
# emphasis or speed can then be compared without random changes of the voice.
last_base = {}
def pace_shift(x, factor):
    """Waveform similarity overlap-add. Keep the pitch while changing the duration."""
    if abs(factor - 1.) < .0001 or len(x) < 4096:
        return x
    hop = RATE // 50
    search = 288
    n = round(len(x) / factor)
    base = np.pad(x.astype(np.float64), (0, 4 * hop + search))
    y = np.zeros(n + 2 * hop, dtype=np.float64)
    y[:2 * hop] = base[:2 * hop]
    w = .5 - .5 * np.cos(np.linspace(0, np.pi, hop))
    for dst in range(hop, n, hop):
        center = round(dst * factor)
        start = max(center - search, 0)
        frame = base[start:center + search + hop]
        prior = y[dst:dst + hop]
        energy = np.cumsum(np.r_[0., frame * frame])
        den = np.sqrt((energy[hop:] - energy[:-hop]).clip(0) * prior.dot(prior) + 1.e-14)
        score = np.correlate(frame, prior, 'valid') / den
        score -= .075 * ((np.arange(len(score)) + start - center) / search) ** 2
        pos = start + int(score.argmax())
        y[dst:dst + hop] = prior * (1 - w) + base[pos:pos + hop] * w
        y[dst + hop:dst + hop * 2] = base[pos + hop:pos + 2 * hop]
    return y[:n].astype(np.float32)

def finish_audio(x, speed, inner_start, inner_end, rests=(), words="", profile=None):
    if x.size < RATE * .12 or not np.isfinite(x).all() or np.max(abs(x)) < .001:
        raise Problem('这次没有得到有效的声音，请再试一次。')
    x = x.copy()
    x -= x.mean()
    # Leave breathing space on either side. Never cut at a vowel peak.
    gate = max(.001, np.max(abs(x)) * .007)
    active = np.flatnonzero(abs(x) > gate)
    if not active.size:raise Problem('这段声音太轻，请重新生成。')
    a, b = int(active[0]), int(active[-1])
    # Do not keep spurious clicks a second before the actual start.
    power = x[:len(x)//240*240].reshape(-1,240).std(1)
    loud = np.flatnonzero(power>np.quantile(power,.93)*.14)
    if loud.size:
        a=max(a,int(loud[0])*240-3100)
        b=min(b,int(loud[-1]+1)*240+2900)
    # Discard only a weak transient separated from the first sustained
    # syllable by a clear initial silence. Keep quiet word onsets attached.
    ceiling=np.quantile(power,.93)
    pulses=np.flatnonzero(power>.085*ceiling)
    if len(pulses)>2:
        for prev,nxt in zip(pulses,pulses[1:]):
            if prev>=38:break
            if nxt-prev>=19 and np.count_nonzero(power[:prev+1]>.265*ceiling)<=1:
                a=max(a,(int(nxt)-6)*240)
                break
    if profile and len(words)>0:
        count=len(re.findall(r"[\u3400-\u9fff]",words))
        if count>=10 and count>=.9*sum(c.isalnum() for c in words):
            used=pulses[(pulses*240>=a-240)&(pulses*240<=b+240)]
            if len(used)>20:
                intervals=np.diff(used)
                duration=(used[-1]-used[0]+1-np.sum(intervals[intervals>=14]-1))/100.
                observed=count/max(.1,duration)
                target=float(np.clip(profile['char_rate'],3.5,6.6))
                if 2.2<observed<9.5:
                    strength,limit=(.47,.86) if BACKEND=='cpu' else (.28,.93)
                    speed*=float(np.clip((target/observed)**strength,limit,1.09))
    if inner_start or inner_end:
        # Remove surplus pre/post roll before adding an explicit rest.
        size=240
        frames=x[:len(x)//size*size].reshape(-1,size)
        energy=np.sqrt((frames*frames).mean(1))
        voiced=np.where(energy>np.quantile(energy,.92)*.045)[0]
        if voiced.size:
            if inner_start: a = max(a, int(voiced[0])*size-500)
            if inner_end: b = min(b, int(voiced[-1]+1)*size+670)
    offset=max(a - (160 if inner_start else 1800),0)
    x = x[offset:b+(210 if inner_end else 2760)]
    x *= min(.89 / np.max(abs(x)), .15 / max(.0001, x.std()))
    x = pace_shift(x, speed)
    x = set_pauses(x,rests,speed,offset)
    n = min(180, x.size // 4)
    x[:n] *= np.linspace(0, 1, n)
    x[-n:] *= np.linspace(1, 0, n)
    return (x.clip(-.99, .99) * 32767).round().astype('<i2').tobytes()

model = None
def start():
    global model, mx, np
    if model is not None:
        return
    import numpy as np
    if BACKEND=="cpu":
        import sherpa_onnx as so
        folder=ROOT/"Models"/"ZipVoice"
        config=so.OfflineTtsConfig(model=so.OfflineTtsModelConfig(
            zipvoice=so.OfflineTtsZipvoiceModelConfig(tokens=str(folder/"tokens.txt"),
                encoder=str(folder/"encoder.onnx"),decoder=str(folder/"decoder.onnx"),
                lexicon=str(folder/"lexicon.txt")+","+str(folder/"lexicon-en-us.txt"),
                vocoder=str(folder/"vocos_24khz.onnx")),
            num_threads=threads(6),provider="cpu",debug=False))
        if not config.validate():raise Problem("本机模型不完整，请重新准备。")
        model=so.OfflineTts(config)
        return
    if not (MODEL / 'model.safetensors').is_file() or not (MODEL / 'speech_tokenizer' / 'model.safetensors').is_file():
        raise Problem('找不到语音模型。请检查声笺的 Models 目录。')
    import mlx.core as mx
    from mlx_audio.tts.utils import load_model
    candidate = load_model(str(MODEL))
    if candidate.sample_rate != RATE or not candidate.speech_tokenizer.has_encoder:
        raise Problem('当前模型不支持参考音频。请检查模型版本。')
    model = candidate

def send(job, event, **kwargs):
    print(json.dumps(dict(id=job, event=event, **kwargs), ensure_ascii=True),file=wire,flush=True)

def say(req):
    job = req["id"]
    if not re.fullmatch(r'[A-Za-z0-9-]{1,64}', job):
        raise Problem("朗读编号无效。")
    params=style(req["style"])
    speed=params["speed"]
    folder=speaker(req['speaker'])
    profile=read(folder/'rhythm.json')
    configure(profile,params["gap"])
    groups=sentence_groups(split_text(req['text']))
    phrases=[combine(group) for group in groups]
    references=[]
    t = time.monotonic()
    send(job, 'load' if model is None else 'ready', count=len(phrases))
    start()
    global last_base
    total = sum(len(p.spoken) for p in phrases)
    next_base = {}
    original = req.get('previous')
    allow_reuse = bool(req.get('reuse',False)) and isinstance(original,str) and original == last_base.get('id')
    saved = last_base.get('waves',{}) if allow_reuse else {}
    prior_edits = last_base.get('edits',{}) if allow_reuse else {}
    next_edits = {}
    done = 0
    work = SESSION / (job + '.part')
    out = SESSION / (job + '.wav')
    seed = int(req.get('seed', secrets.randbits(30)))
    try:
        with wave.open(str(work), 'wb') as wav:
            wav.setparams((1,2,RATE,0,'NONE','not compressed'))
            wav.writeframesraw(bytes(int(.075 * RATE) * 2))
            def render(phrase,idx,branch,inner_start,inner_end):
                s=phrase.spoken
                key=select(folder,params,phrases[idx].spoken,profile)
                if not branch:references.append(key)
                audio=folder/(key+'.wav')
                prompt=(folder/(key+'.txt')).read_text('utf8').strip()
                if not prompt or '<|' in prompt:raise Problem("这段声音缺少有效转写，请改选参考音。")
                tag=(idx,branch,req['speaker'],key,prompt,s)
                if tag in saved:
                    dry=saved[tag]
                elif BACKEND=='cpu':
                    import sherpa_onnx as so
                    with wave.open(str(audio),'rb') as w:
                        ref=np.frombuffer(w.readframes(w.getnframes()),'<i2').astype(np.float32)/32768.
                    cfg=so.GenerationConfig()
                    cfg.reference_audio=ref
                    cfg.reference_sample_rate=RATE
                    cfg.reference_text=prompt
                    cfg.num_steps=4
                    cfg.extra={"min_char_in_sentence":"35"}
                    gen=model.generate(s,cfg)
                    if gen.sample_rate!=RATE:raise Problem("语音模型采样率不兼容。")
                    dry=np.asarray(gen.samples,dtype=np.float32)
                    if len(dry)<RATE*.12 or len(dry)>RATE*max(10,len(s)*.68):
                        raise Problem("这次生成长度异常，请把长句分段再试。")
                else:
                    mx.random.seed(seed+idx+branch*919)
                    cap=max(100,int(len(s)*6.4+55))
                    parts,tokens=[],0
                    generated=model.generate(text=s,lang_code='chinese',ref_audio=str(audio),
                                  ref_text=prompt,max_tokens=cap,temperature=.68,top_p=1.,top_k=0,
                                  stream=True,streaming_interval=1.44,verbose=False)
                    for chunk in generated:
                        y=np.asarray(chunk.audio,dtype=np.float32).reshape(-1)
                        if len(y):parts.append(y)
                        tokens+=int(chunk.token_count)
                        estimated=min(.95,tokens/(2.7*len(s)+8))
                        send(job,'reading',index=idx+1,count=len(phrases),
                             fraction=(done+estimated*len(s))/total)
                    if not parts or tokens>=cap:
                        raise Problem('第 %d 段没有正常收尾。请给长句加上停顿，再试一次。' % (idx+1))
                    dry=np.concatenate(parts)
                next_base[tag]=dry
                # Re-running overlap-add can vary unvoiced detail. Cache its
                # result, keyed by the words and positions, not rest durations.
                edit_key=(tag,params["pitch"],params["expression"],params["focus"],tuple(phrase.accents),tuple(pos for pos,_ in phrase.rests))
                rests=[]
                if edit_key in prior_edits:
                    edit=prior_edits[edit_key]
                    next_edits[edit_key]=edit
                    if edit is None:raise Separate()
                    dry,intervals=edit
                    rests=[(a,b,t) for (a,b),(_,t) in zip(intervals,phrase.rests)]
                elif phrase.accents or phrase.rests or params["pitch"] or params["expression"]!=1.:
                    send(job,'format',index=idx+1,count=len(phrases),fraction=(done+.96*len(s))/total)
                    try:
                        aligned=alignment(dry,phrase) if phrase.rests or phrase.accents else None
                    except Problem:
                        if phrase.rests:
                            next_edits[edit_key]=None
                            raise Separate()
                        raise
                    warp=[]
                    if phrase.accents or params["pitch"] or params["expression"]!=1.:
                        emphasis=ranges_for(dry,phrase,aligned) if phrase.accents else []
                        dry=strengthen(dry,emphasis,warp,params["pitch"],params["expression"],params["focus"])
                    if phrase.rests:
                        try:
                            rests=quiet_boundaries(dry,phrase,aligned,warp)
                        except Separate:
                            next_edits[edit_key]=None
                            raise
                    next_edits[edit_key]=(dry,[(a,b) for a,b,_ in rests])
                return finish_audio(dry,speed,inner_start,inner_end,rests,s,profile)

            def silence(duration):
                wav.writeframesraw(bytes(round(duration*RATE)*2))

            for idx,phrase in enumerate(phrases):
                send(job,'reading',index=idx+1,count=len(phrases),fraction=done/total)
                final=idx+1==len(phrases)
                try:
                    pcm=render(phrase,idx,0,idx>0,not final)
                    wav.writeframesraw(pcm)
                except Separate:
                    # Avoid splicing a syllable. An independently spoken clause is
                    # safer if the model gave us no quiet boundary at this word.
                    group=groups[idx]
                    for k,part in enumerate(group):
                        last=k+1==len(group)
                        pcm=render(part,idx,k+1,idx>0 or k>0,not (last and final))
                        wav.writeframesraw(pcm)
                        if not last:silence(max(.025,part.pause-.048))
                silence(.22 if final else max(.025,phrase.pause-.048))
                done+=len(phrase.spoken)
            length = wav.getnframes() / RATE
        os.replace(work, out)
        last_base = dict(id=job, waves=next_base, edits=next_edits)
        send(job,'done',seconds=length,elapsed=time.monotonic()-t,references=references)
    finally:
        work.unlink(missing_ok=True)

if __name__ == '__main__':
    wire = sys.stdout
    sys.stdout = sys.stderr
    for line in sys.stdin:
        req = {}
        try:
            req = json.loads(line)
            say(req)
        except Problem as e:
            send(req.get('id',''), 'error', message=str(e))
        except Exception as e:
            send(req.get('id',''), 'error', message='这次合成没有完成。请重试或缩短段落。' + '（' + type(e).__name__ + '）')
