"""Voice choice and speaking styles. No audio or text leaves this module."""
import math
import re
from core import Problem,read
import cadence

DEFAULTS=[
    dict(id="original",name="本色",ref="auto",speed=1.,pitch=0.,expression=1.,gap=1.,focus=1.,
         note="用自然的中文口语，保留我的措辞习惯，少加修饰。"),
    dict(id="warm",name="温和",ref="auto",speed=.94,pitch=-.3,expression=.93,gap=1.18,focus=.88,
         note="温和、平实，留一点思考的停顿。避免假客气和多余承诺。"),
    dict(id="crisp",name="干练",ref="auto",speed=1.08,pitch=.2,expression=.94,gap=.82,focus=1.12,
         note="表达简明，重要信息靠前。保留每个条件和限定，用短句。"),
    dict(id="story",name="讲故事",ref="auto",speed=.97,pitch=.65,expression=1.18,gap=1.12,focus=1.14,
         note="像当面讲一件事，语调有起伏，长短句交替。不要虚构情节、人物或细节。")
]
RANGES={"speed":(.78,1.3),"pitch":(-2.4,2.4),"expression":(.78,1.24),"gap":(.72,1.38),"focus":(.65,1.35)}
def style(raw):
    if not isinstance(raw,dict):raise Problem("请选择一种说话方式。")
    result={}
    for key,(lo,hi) in RANGES.items():
        value=float(raw.get(key,DEFAULTS[0][key]))
        if not lo<=value<=hi:raise Problem("声音调节超出范围。")
        result[key]=round(value,3)
    for k,n in [("name",22),("note",600),("id",40),("ref",18)]:
        val=str(raw.get(k,DEFAULTS[0][k])).strip()
        if len(val)>n or (k!="note" and not val):raise Problem("请检查人格名称或改稿要求。")
        result[k]=val
    if not re.fullmatch("[a-z0-9_-]{1,40}",result["id"]):raise Problem("人格编号无效。")
    if not re.fullmatch("auto|casual|bright|ref[0-9]{2}",result["ref"]):raise Problem("请选择有效的参考音。")
    return result

def bank(folder):
    if (folder/'pool.json').exists():
        return [r for r in read(folder/'pool.json') if re.fullmatch("casual|bright|ref[0-9]{2}",r["key"])]
    return [{"key":"casual"},{"key":"bright"}]

def select(folder,params,text,profile):
    refs=bank(folder)
    if params["ref"]!="auto":
        return params["ref"] if params["ref"] in {r["key"] for r in refs} else "casual"
    question=cadence.key(text)=="question"
    expressive=params["expression"]>1.05 or "！" in text or "!" in text
    if not refs or "quality" not in refs[0]:
        return "bright" if expressive or question else "casual"
    target=profile["f0_hz"][1]
    pitch=target*2**((params["pitch"]*.65+(.55 if question else 0))/12)
    speed=profile["char_rate"]*(1.+.58*(params["speed"]-1.))
    span=12*math.log2(profile["f0_hz"][2]/profile["f0_hz"][0])*params["expression"]
    measured=cadence.aim(profile,text)
    if measured:
        mix=.65*measured["count"]/(measured["count"]+8)
        pitch*=1+mix*(measured["f0"]/target-1)
        speed+=mix*(measured["pace"]-profile["char_rate"])
        span=(1-mix)*span+mix*measured["span"]*params["expression"]
    length=sum(c.isalnum() for c in text)
    def score(row):
        return (.44*min(row["quality"],34)
            - (.28*min(6,abs(row.get("ending",0.)-measured["ending"])) if measured else 0)
            - abs(12*math.log2(row["f0"]/pitch))*.65
            - abs(row["pace"]-speed)*.93 -abs(row["span"]-span)*.61
            - min(25,abs(row["length"]-length))*.05
            + (3.8 if question and row["question"] else -1.4 if row["question"] else 0)
            + (.65 if expressive and row["key"]=="bright" else 0)
            + (.35 if not expressive and row["key"]=="casual" else 0))
    return max(refs,key=score)["key"]

def suggest(text,profile):
    """Suggest only at discourse boundaries, never split an emphasized span."""
    hints=profile.get("boundaries",{})
    ordinary=hints.get("gaps",0)/max(1,hints.get("slots",1))
    spacing=int(max(4,min(9,hints.get("minimum",5))))
    count=0
    def revise(m):
        nonlocal count
        line=m[0]
        if line.startswith('【') or len(line)<max(11,hints.get('typical',12)):return line
        proposals=[]
        for i in range(spacing,len(line)-spacing+1):
            left,right=line[max(0,i-6):i],line[i:i+6]
            proposal=cadence.propose(left,right,hints,ordinary)
            if proposal:
                strength,duration=proposal
                proposals.append((strength,i,duration))
        picked={}
        for _,i,duration in sorted(proposals,reverse=True):
            if all(abs(i-j)>=spacing for j in picked):
                picked[i]="‖" if duration>=profile.get('cutoff_sec',.35) else "｜"
        count+=len(picked)
        return "".join(picked.get(i,"")+c for i,c in enumerate(line))
    result=re.sub(r"【[^【】]*】|[\u3400-\u9fff]+",revise,text)
    return result,count
