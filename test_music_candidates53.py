import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from music_catalog43 import FIELDS
from music_audio import Review
from music_brainz53 import alternatives, Catalog
from music_candidates53 import plan, execute


def uid(n):
    return 'abcd1000-1000-1000-8000-' + str(n).zfill(12)


class Evidence(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.live, self.ref = [Path(tmp.name)/n for n in ('live', 'ref')]
        for p in (self.live, self.ref):
            c = sqlite3.connect(p)
            for name, fields in FIELDS.items():
                c.execute(f'CREATE TABLE {name} (' + ','.join(fields.split()) + ')')
            if p==self.ref:
                c.execute("INSERT INTO ArtistMetadata VALUES(1,?,'North','','','')",(uid(1),))
                c.execute("INSERT INTO Artists(Id,ArtistMetadataId) VALUES(2,1)")
                c.execute("INSERT INTO Albums VALUES(3,?,'Collection','',0,'','Album','[]','',1,1)",(uid(2),))
                c.execute("INSERT INTO AlbumReleases VALUES(4,?,3,'Collection','Official',0,'','','',1,1)",(uid(3),))
                c.execute("INSERT INTO Tracks VALUES(5,?,'Orange',0,150000,1,1,'1',?,4,1)",(uid(4),uid(5)))
            c.commit()
            c.close()
        self.e = dict(id='x',status='audio',ms=150200,path='North/01 Orange.wav',folder='North',
                      stamp=[],sha256='a'*64,tags=dict(artist='North',title='Orange',album='Collection',
                      musicbrainz_albumid=uid(3),musicbrainz_releasetrackid=uid(4),musicbrainz_trackid=uid(5)))
        self.h = dict(status='ok',confidence=98,artist='North',title='Orange')
        self.aux = {}

    def result(self):
        (i,reason,row),=plan(self.live,self.ref,[(self.e,self.h)],self.aux,
                             excludes=['remix'],quality=1,metadata=2)
        return reason,row

    def test_exact_and_approved_alternative(self):
        state,row=self.result()
        self.assertEqual(state,'preview')
        self.assertNotIn('original_ver',row)
        self.assertTrue(row['proof53']['official'])
        self.assertEqual(row['new_artist'],uid(1))
        self.e['tags'].update(musicbrainz_albumid=uid(7),musicbrainz_releasetrackid=uid(8))
        self.assertEqual(self.result()[1]['original_ver'],uid(7))
        self.e['tags']['musicbrainz_trackid']=uid(9)
        self.assertIsNone(self.result()[1])

    def test_refuse_guesses_and_collisions(self):
        self.aux={'x':{'musicbrainz_trackid':[uid(9)]}}
        self.assertEqual(self.result()[0],'ambiguous')
        self.aux={}
        self.e['folder']='Elsewhere'
        self.assertEqual(self.result()[0],'path')
        self.h['acoustic']={'recordings':[uid(10)]}
        self.assertEqual(self.result()[0],'acoustic')
        self.h['acoustic']={}
        self.e['ms']=198200
        self.assertEqual(self.result()[0],'duration')

    def test_structured_secondary_types_from_lidarr_export(self):
        import json
        with sqlite3.connect(self.ref) as c:
            for raw in ([dict(id=1,name="Compilation")], ["Compilation"], [dict(id=1)], ["Demo","Demo"]):
                c.execute("UPDATE Albums SET SecondaryTypes=?",(json.dumps(raw),))
                c.commit()
                reason,row=self.result()
                if raw in ([dict(id=1,name="Compilation")], ["Compilation"]):
                    self.assertEqual(row["typ"],["Compilation"])
                else:
                    self.assertIsNone(row)
        c.close()

    def test_partial_and_nonofficial_reference(self):
        c=sqlite3.connect(self.ref)
        for sql in ('UPDATE AlbumReleases SET TrackCount=2',
                    "UPDATE AlbumReleases SET TrackCount=1,Status='Bootleg'"):
            c.execute(sql)
            c.commit()
            self.assertIsNone(self.result()[1])
        c.close()

    def test_rebuild_on_apply_and_require_artist(self):
        class DB:
            config={'exclude':[]}
        with patch('music_discovery53.execute') as post:
            def check(artist):
                execute({},DB(),None,self.live,self.ref,self.e,self.h,self.aux,
                        quality=1,metadata=2,allow_new_artist=artist)
            with self.assertRaises(Review):
                check(None)
            post.assert_not_called()
            check(uid(1))
            self.assertEqual(post.call_args.args[3]['proof53']['tid'],uid(4))

    def test_catalogue_is_lookup_only(self):
        release={'status':'Official','id':uid(3),'release-group':{'id':uid(2),'primary-type':'Album'}}
        data=dict(id=uid(5),video=False,releases=[release,release,dict(release,status='Bootleg')])
        self.assertEqual(alternatives(data,uid(5)),[uid(2)])
        self.assertEqual(alternatives(data,uid(6)),[])
        with self.assertRaises(ValueError):
            Catalog().lookup('release','private filename.mp3')
