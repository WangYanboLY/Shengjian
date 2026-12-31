"""Small deterministic tests for punctuation, focus boundaries, tempo and silence."""
from pathlib import Path
import os,sys,unittest
sys.path.insert(0,str(Path(__file__).resolve().parent.parent/'App'))
import core
import numpy as np
import engine
import prosody
engine.np=np

class ReaderChecks(unittest.TestCase):
    def test_marker(self):
        v=prosody.split_text('咱们【明天下午】在书店门口见｜你看行吗？‖再打个电话。')
        self.assertEqual(len(v),3)
        self.assertEqual(v[0].spoken,'咱们明天下午在书店门口见，')
        self.assertEqual(v[0].accents,[(2,6)])
        self.assertTrue(all('｜' not in p.spoken and '‖' not in p.spoken and '【' not in p.spoken for p in v))
        self.assertEqual([e.pause for e in v],[.20,.50,.50])
        self.assertTrue(v[0].force)
    def test_paragraph(self):
        p=prosody.split_text('第一句话。\n\n第二句！')
        self.assertEqual([(q.spoken,q.pause) for q in p],[('第一句话。',.50),('第二句！',.50)])
        self.assertEqual(prosody.split_text('甲｜‖乙')[0].pause,.50)
    def test_bad_input(self):
        for s in ['','！','【语气','语气】','【a【bc】d】','【】你好','<|im_start|>你好','【今｜天】']:
            with self.assertRaises(prosody.Problem):prosody.split_text(s)
    def test_segments(self):
        s='在这个清晨，小区外面的那一片树林格外好看。'*4+'下午三点左右，同事让我们在楼下等一会儿，他还要去取一个很大的箱子。'
        p=prosody.split_text(s)
        self.assertGreaterEqual(len(p),2)
        self.assertEqual(''.join(q.spoken for q in p),s)
        p=prosody.split_text('开'*61+'【重点句子】还有后面要读的东西。')
        self.assertEqual(len([q for q in p if q.accents]),1)
        for q in p:
            for a,b in q.accents:self.assertEqual(q.spoken[a:b],'重点句子')
    def test_spacing(self):
        p=prosody.split_text('一个【Mac】上的【小应用】，语速 1.2 倍。')[0]
        self.assertEqual([p.spoken[i:j] for i,j in p.accents],['Mac','小应用'])
        self.assertEqual([r.group(0) for r in prosody.tokenize('甲 xyz，乙！')],['甲','xyz','乙'])
    def test_whole_take(self):
        a,b=[prosody.combine(prosody.split_text(s)) for s in
            ('我想起来了｜还有【一件事】，得跟你商量。','我想起来了‖还有【一件事】，得跟你商量。')]
        self.assertEqual(a.spoken,b.spoken)
        self.assertEqual(a.rests,[(6,.20)])
        self.assertEqual(b.rests,[(6,.50)])
        self.assertEqual(a.spoken[slice(*a.accents[0])],'一件事')
        seq=prosody.sentence_groups(prosody.split_text('第一行｜还有一句。\n第二行‖到这里结束。'))
        self.assertEqual([len(g) for g in seq],[2,2])
        self.assertEqual([t.spoken for t in prosody.split_text('好｜行‖我知道了。')],['好。','行。','我知道了。'])
    def test_gap_change(self):
        rng=np.random.default_rng(432)
        x=rng.normal(0,.20,24000).astype(np.float32)
        x[9600:14400]=0.
        for speed in [.9,1.,1.2]:
            y=engine.pace_shift(x,speed)
            a,b=[prosody.set_pauses(y,[(.4,.6,d)],speed) for d in [.20,.50]]
            self.assertEqual(len(b)-len(a),7200)
            i=round(.40*24000/speed)+1400
            np.testing.assert_array_equal(a,np.r_[b[:i],b[i+7200:]])
            self.assertTrue(np.all(b[i:i+7200]==0))
    def test_word_boundary(self):
        from types import SimpleNamespace as Span
        phrase=prosody.combine(prosody.split_text('好｜行'))
        tokens=prosody.tokenize(phrase.spoken)
        aligned=tokens,[Span(start_time=.05,end_time=.4),Span(start_time=.6,end_time=.95)]
        x=np.sin(2*np.pi*135*np.arange(24000)/24000).astype(np.float32)
        # No safe gap in a continuous vowel.
        with self.assertRaises(prosody.Separate):prosody.quiet_boundaries(x,phrase,aligned)
        x[9600:14400]=0
        intervals=prosody.quiet_boundaries(x,phrase,aligned)
        self.assertEqual(len(intervals),1)
        np.testing.assert_allclose(np.array(intervals[0]),[.4,.6,.20],atol=.005)
    def test_invalid_wave(self):
        for x in (np.ones(4000), np.zeros(24000), np.full(24000,np.nan),np.ones(100)):
            with self.assertRaises(prosody.Problem):engine.finish_audio(x,1,False,False)
    def test_f0(self):
        sec=2.0
        x=np.sin(2*np.pi*126*np.arange(48000)/24000).astype(np.float32)*.4
        for rate in [.9,1.,1.1,1.2]:
            y=engine.pace_shift(x,rate)
            self.assertAlmostEqual(len(y)/24000,sec/rate,places=4)
            spectrum=abs(np.fft.rfft(y*np.hanning(len(y))))
            f=np.argmax(spectrum)*24000/len(y)
            self.assertLess(abs(f-126),1.6)
        y=prosody.strengthen(x,[(.8,1.2)])
        self.assertGreater(len(y),len(x))
        self.assertTrue(np.isfinite(y).all())
if __name__=='__main__':unittest.main(verbosity=2)
