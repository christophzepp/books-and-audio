"""Contract checks for the native APIs. Deliberately never contacts a live catalog."""
from copy import deepcopy
import unittest

from catalog_arr57 import Arr
from catalog_match57 import Snapshot


class ArrContract(unittest.TestCase):
    def setUp(self):
        self.author = dict(id=19, authorName='Beispiel', foreignAuthorId='gr:105',
                           qualityProfileId=2, metadataProfileId=4, path='/books/Beispiel')
        self.book = dict(id=7, authorId=19, title='Band', authorTitle='Beispiel Band',
                         foreignBookId='gr:101', asin='B012345678', mediaType='audiobook',
                         statistics=dict(bookFileCount=0, sizeOnDisk=0), hasFiles=False,
                         monitored=False, ebookMonitored=False, audiobookMonitored=False,
                         addOptions=dict(addType='automatic',searchForNewBook=False))
        self.files = []
        self.actions = []
        self.lookup = [dict(self.book, author=self.author, id=0)]
        self.service = Arr('chaptarr', self.request)
        self.row = Snapshot(self.service).by_id['7']

    def request(self, method, path, *, params=None, json=None):
        self.assertTrue(path.startswith('/api/v1/'))
        route = path[8:]
        if method != 'GET':
            self.actions.append((method,route,params,json))
            return None
        if route == 'author':
            return [self.author]
        if route == 'book':
            return iter([self.book])
        if route == 'bookfile':
            self.assertEqual(params,{'bookId':7})
            return self.files
        if route == 'book/7':
            return self.book
        if route == 'book/lookup':
            self.assertEqual(params['term'],'Band')
            return self.lookup
        raise AssertionError(path)

    def test_native_author_and_identity(self):
        self.assertEqual(self.row['author'],'Beispiel')
        self.assertEqual(self.row['ids'],['asin:B012345678','gr:101'])
        self.assertIs(self.row['files'],False)
        self.assertTrue(self.row['automatic'])
        self.book['foreignBookId'] = 'local:listenarr-1'
        self.assertIn('local:listenarr-1',Snapshot(self.service).by_id['7']['ids'])

    def test_explicit_metadata_only_single_format(self):
        self.assertTrue(self.service.remove(self.row))
        self.assertEqual(self.actions,[('DELETE','book/7',dict(deleteFiles='false',
            addImportListExclusion='false',applyToBothFormats='false'),None)])

    def test_numeric_local_ids_do_not_authorize_an_external_import_or_deletion(self):
        self.book.update(foreignBookId='', localBookId='55590', asin=None, titleSlug='band-listenarr-123')
        dest = Snapshot(self.service)
        row = dest.by_id['7']
        self.assertEqual(row['ids'], ['local:listenarr-123'])
        self.assertFalse(dest.unique(row))
        for slug in ('band-listenarr-123-copy', 'band-listenarr-0', 'ordinary-title'):
            self.book['titleSlug'] = slug
            self.assertEqual(Snapshot(self.service).by_id['7']['ids'], [])

    def test_revalidate_identity_ownership_and_file_count_before_removal(self):
        original = deepcopy(self.book)
        for changes in (dict(id=11),dict(title='Anders'),dict(mediaType='ebook'),dict(tags=[3]),
                        dict(monitored=True),dict(audiobookMonitored=True),dict(ebookMonitored=True),
                        dict(hasFiles=True),dict(statistics={}),dict(statistics=dict(bookFileCount=1)),
                        dict(addOptions={}),dict(addOptions=dict(addType='manual',searchForNewBook=False))):
            self.book = dict(original,**changes)
            self.assertFalse(self.service.remove(self.row), changes)
        self.book = original
        self.files = [dict(id=41)]
        self.assertFalse(self.service.remove(self.row))
        self.assertFalse(self.actions)

    def test_add_scopes_format_existing_author_no_automatic_search(self):
        self.assertTrue(self.service.add(self.row))
        method,route,_,body = self.actions[0]
        self.assertEqual((method,route),('POST','book'))
        self.assertEqual(body['author'],dict(id=19,authorName='Beispiel'))
        self.assertEqual(body['mediaType'],'audiobook')
        self.assertFalse(body['monitored'] or body['addOptions']['searchForNewBook'])
        self.assertNotIn('id',body)
        self.assertEqual(len(self.actions),1)

    def test_duplicate_invalid_ids_author_and_format_are_rejected(self):
        original = deepcopy(self.lookup[0])
        for changes in (dict(id=2),dict(author={}),dict(mediaType='ebook'),dict(foreignBookId='gr:102'),
                        dict(asin='B012345679'),dict(author=dict(self.author,id=99))):
            self.lookup = [dict(original,**changes)]
            self.assertFalse(self.service.add(self.row),changes)
        self.lookup = [original, original]
        self.assertFalse(self.service.add(self.row))
        self.assertFalse(self.service.add(dict(self.row,author='Unbekannt')))
        self.assertFalse(self.actions)

    def test_readarr_and_bookshelf_use_their_own_profiles(self):
        for name in ('bookshelf','readarr'):
            self.service = Arr(name,self.request)
            row = Snapshot(self.service).by_id['7']
            self.assertTrue(self.service.add(row))
            last = self.actions[-1][-1]
            self.assertEqual(last['author']['qualityProfileId'],2)
            self.assertFalse(last['addOptions']['searchForNewBook'])
            self.assertTrue(self.service.remove(row))
            self.assertNotIn('applyToBothFormats', self.actions[-1][2])
