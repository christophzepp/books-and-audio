import unittest

import music_recognition52 as r
import music_archive52 as a
from music_audio import Review


class State(dict):
    put = dict.__setitem__


class TestRecognition(unittest.TestCase):
    def test_names(self):
        self.assertEqual(r.parse_filename('02_Ünison – Heimkehr.mp3'), ('Ünison','Heimkehr'))
        self.assertEqual(r.parse_filename('001.wav'), ('',''))
        self.assertEqual(r.parse_filename('/opt/data/02.wav'), ('',''))
        self.assertEqual(r.normalize('Déjà-vu'), 'dejavu')

    def test_configuration(self):
        db = State()
        opt = dict(revision='', confirmed=True, aliases=[['Urban', 'Urban X']], external=True,
                   key='secretkey', user_key='userkey')
        cfg = r.configure(db, {'seal':lambda v:'sealed-'+v}, opt)
        self.assertNotIn('secretkey', repr(cfg))
        self.assertNotIn('userkey', repr(cfg))
        self.assertTrue(cfg['key_set'] and cfg['user_set'])
        with self.assertRaises(Review):
            r.configure(db, {}, opt)
        self.assertEqual(r._choices(['urban x'],cfg['aliases']), ['Urban'])
        for bad in ([['a','b'],['b','c']], [['A','b'],['a','c']], [['','one']]):
            with self.assertRaises(Review):
                r.configure(db, {}, dict(opt, revision=cfg['revision'], aliases=bad))
        out = r.configure(db, {}, dict(opt, revision=cfg['revision'], key='', user_key='',
                                       external=False, forget=True))
        self.assertFalse(out['key_set'] or out['user_set'])

    def test_unmatched_no_directory(self):
        row = dict(id='unit',root='/private',rel='secret/x.mp3', filename='01 - Urban - Stern.mp3')
        seen = []
        out = r._recognize([row], {'Urban':'Urban X'}, False, None, None,
                           lambda items: seen.extend(items) or {'unit':{'status':'unknown'}})
        self.assertNotIn('secret',repr(seen))
        self.assertEqual((seen[0]['title'], seen[0]['aliases'], seen[0]['candidates']),('Stern',['Urban X'],[]))
        self.assertEqual(out['unit']['confirmed_aliases'], ['Urban X'])
        with self.assertRaises(Review):
            r._recognize([row,row],{},False,None,None,None)
        with self.assertRaises(Review):
            r._recognize([row],{},False,None,None,lambda items:{})

    def test_summary(self):
        stats = a.totals([dict(result=dict(status='unknown',model='m',cached=True)),
                          dict(result=dict(status='ok',model='m',acoustic=dict(status='indexed',matches=['A']))),
                          dict(result=dict(status='error'))])
        self.assertEqual([stats[k] for k in ('total','answered','unknown','cached','samples','hits','errors')],
                         [3,2,1,1,1,1,1])

    def test_independent_confirmation(self):
        row = dict(path='Urban - Stern.mp3',tags={},ms=160000)
        t = dict(tid=1,ft='t',rec='r',rel='q',arid=2,aid=3,rid=4,gid='g',artid='ar',title='Stern',
                 file=0,ms=160000,album='Weg',tart=None,artist='Urban X',active=1,state='Official')
        hint = dict(status='ok',artist='Urban X',title='Stern',confidence=98)
        def resolve(h, entry=row, tracks=(t,), occupied=(), reserved=(), excludes=()):
            return a.resolve_one(entry,h,tracks,occupied,reserved,excludes)['state']
        self.assertEqual(resolve(hint),'review')
        verified = dict(hint,confirmed_aliases=['Urban X'])
        self.assertEqual(resolve(verified),'candidate')
        for change in (dict(tags={'musicbrainz_trackid':'other'}),dict(ambiguous=True),
                       dict(tags={'album':'Live in Bonn'})):
            self.assertEqual(resolve(verified,dict(row,**change)),'review')
        self.assertEqual(resolve(verified,tracks=(t,dict(t,tid=10,rec='r2'))),'review')
        self.assertEqual(resolve(verified,occupied=['r']),'present')
        self.assertEqual(resolve(verified,tracks=[dict(t,file=13)]),'present')
        self.assertEqual(resolve(verified,reserved=[3]),'unresolved')
        self.assertEqual(resolve(verified,excludes=['stern']),'unresolved')
        self.assertEqual(resolve(verified,tracks=[dict(t,state='Bootleg')]),'unresolved')
        self.assertEqual(resolve(verified,dict(row,ms=120000)),'unresolved')
        self.assertEqual(resolve(dict(verified,acoustic={'recordings':['r2']})),'review')
        self.assertEqual(resolve(dict(hint,acoustic={'recordings':['r']})),'candidate')
