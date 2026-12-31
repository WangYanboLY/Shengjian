"""Small, local estimates for prompt choice and pause suggestions.

Retain summary values and counts for a closed set of discourse markers.
Never persist recognized phrases here. All features are optional.
"""
from collections import defaultdict
import math
import re
from statistics import median

QUESTION=re.compile(r"吗$|呢$|么$|怎么|什么|为什么|是不是|能不能|可不可以|多少|哪[里个天]|有没有|要不要|如何|行不行")
BEFORE=("然后","但是","不过","因为","如果","所以","而且","比如说","另外","其实","第一","第二","总之",
        "但是呢","与此同时","换句话说","也就是说","接下来","另一方面","除此之外","我想问","我觉得",
        "也就是","你看","那你","那我","那就","还有一个","我现在","这样的话","我希望","我说的是",
        "也许","或者说","不然","那这个","首先","其次","最后","问题是","关键是","也可以","只不过",
        "能不能","你能不能","能不能够","可不可以","好不好","是不是","怎么说","就是说","对吧")
AFTER=("吧","啊","吗","呢","一下","的话","的时候","以后","之后","对吧","就是说","对不对","好不好","是不是",
       "就行","就可以了","知道了","明白了","完了","这样","这个问题","这件事","为止","之前","对了",
       "没关系","我觉得","可以吗","行吗","对不对","说实话","是这样的","现在","首先","最后")
AFTER=tuple(dict.fromkeys(AFTER))
FALLBACK=("然后","但是","不过","与此同时","换句话说","也就是说","所以","如果","接下来","另一方面")
ENDERS="吗呢吧啊了的么呀"

def key(text):
    plain=re.sub(r"[^\u3400-\u9fff]","",text)
    if any(mark in text for mark in "?？") or QUESTION.search(plain):
        return "question"
    return "statement"

def contours(rows):
    """Measured distributions guide prompt choice. They never replace Mandarin tones."""
    groups=defaultdict(list)
    for row in rows:
        s=row["plain"]
        groups[key(s)].append(row)
        if s and s[-1] in ENDERS:groups[s[-1]].append(row)
    result={}
    for k,group in groups.items():
        if len(group)<4:continue
        result[k]=dict(count=len(group),f0=round(median(r["base"][1] for r in group),2),
          pace=round(median(r["pace"] for r in group),2),
          span=round(median(12*math.log2(r["base"][2]/r["base"][0]) for r in group),2),
          ending=round(median(r["end"] for r in group),2))
    return result

def aim(profile,text):
    bank=profile.get("contours",{})
    clean=re.sub(r"[^\u3400-\u9fff]","",text)
    prior=bank.get(key(text),{})
    particle=bank.get(clean[-1:],{})
    return particle if particle.get("count",0)>=8 else prior

def patterns(rows):
    """Collect timed word-boundary counts, including joins within a long source."""
    lengths=[]
    slots=matches=0
    cues=defaultdict(list)
    def observe(left,right,seconds):
        for k in BEFORE:
            if right.startswith(k):cues[('before',k)].append(seconds)
        for k in AFTER:
            if left.endswith(k):cues[('after',k)].append(seconds)
    previous=None
    for row in rows:
        t=row["plain"]
        last=0
        if previous and row.get("connected") and row.get("sequence")==previous.get("sequence",-2)+1:
            gap=row.get("join",0.)
            slots+=1
            matches+=int(gap>0)
            observe(previous["plain"][-6:],t[:6],gap)
        slots+=len(t)-1
        for j in range(1,len(t)):
            rest=row["cues"].get(j,0)
            if rest:
                matches+=1;lengths.append(j-last);last=j
            observe(t[max(0,j-6):j],t[j:j+6],rest)
        previous=row
    lengths.sort()
    typical=median(lengths) if lengths else 13
    spacing=lengths[len(lengths)//4] if lengths else 5
    box=dict(gaps=matches,slots=slots,typical=max(9,min(24,round(typical))),
             minimum=max(4,min(9,round(spacing))),before={},after={})
    for (side,word),obs in cues.items():
        hit=[p for p in obs if p]
        if len(obs)>=3 and len(hit)>=2:
            box[side][word]=dict(count=len(obs),pauses=len(hit),median=round(median(hit),2))
    return box

def valid(left,right):
    if right.startswith(("然后者","但是非","然后天","第一个","第二个")):return False
    if left.endswith(("虽","突","显","既","自","仍","居","当","果","竟","偶")) and right.startswith("然"):return False
    if left.endswith(("酒吧","网吧","贴吧","咖啡吧")) or left.endswith("吧") and right.startswith("台"):return False
    if left.endswith("一下") and right.startswith(("子","午","班","车","雨")):return False
    if left.endswith("现在") and right.startswith(("于","场")):return False
    if left.endswith("以后") and right.startswith(("者","面","台")):return False
    if left.endswith("一") and right.startswith(("下","样","种","个","件","般","起")):return False
    return True

def propose(left,right,stats,ordinary):
    if not valid(left,right):return
    evidence=[]
    for side,same in (("before",right.startswith),("after",left.endswith)):
        for word,obs in stats.get(side,{}).items():
            if not same(word):continue
            p=(obs["pauses"]+8*ordinary)/(obs["count"]+8)
            if p>max(.075,2.15*ordinary) and obs["pauses"]>=2:
                evidence.append((p,obs["median"]))
    if evidence:return max(evidence)
    if right.startswith(FALLBACK):return .086,.2
