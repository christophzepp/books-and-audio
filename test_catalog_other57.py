import unittest
from unittest.mock import Mock, call, patch

from catalog_match57 import Snapshot
from catalog_other57 import Audiobookshelf, BookOrbit, Listenarr


def book(**changes):
    return dict(dict(id=5, title='Der Turm', authors=['A. Beispiel'], asin='b000000123',
                     fileCount=0, monitored=False), **changes)


def abs_item(**changes):
    return dict(dict(id='i', libraryId='reading', mediaType='book', media=dict(
        audioFiles=[{}], metadata=dict(asin='B000000123', title='Der Turm',
                                       authors=[dict(id='a', name='A. Beispiel')]))), **changes)


def card(**changes):
    return dict(dict(id=3, libraryId=7, title='Der Turm', authors=['A. Beispiel'], formats=['epub'],
                     providerIds=dict(goodreads='123'), isbn13='978-3-16-148410-0'), **changes)


def page(*cards, **changes):
    return dict(dict(items=list(cards), total=len(cards), page=0, size=200), **changes)


class ListenarrCatalog(unittest.TestCase):
    def test_slim_list_is_an_audiobook_catalog(self):
        request = Mock(return_value=[book(), book(id=8, asin=None, fileCount=1, monitored=True)])
        snap = Snapshot(Listenarr(request))
        request.assert_called_once_with('GET', '/api/v1/library')
        self.assertEqual(snap.by_id['5'], dict(id='5', title='Der Turm', author='A. Beispiel',
                         ids=['asin:B000000123', 'local:listenarr-5'], files=False, automatic=False,
                         monitored=False, format='audiobook'))
        self.assertTrue(snap.by_id['8']['files'])
        self.assertFalse(snap.unique(snap.by_id['8']))

    def test_bad_rows_never_look_like_empty_or_missing_titles(self):
        for reply in (None, {}, [book(), book()], [book(id=True)], [book(monitored='false')],
                      [book(fileCount=-1)], [book(authors=[42])]):
            with self.subTest(reply=reply), self.assertRaises(ValueError):
                Listenarr(Mock(return_value=reply)).snapshot()

    def test_only_one_specific_unmonitored_add_and_no_search(self):
        row = dict(id='other', title='Der Turm', author='A. Beispiel', ids=['asin:B000000123'],
                   format='audiobook', path='/unrelated', monitored=True, files=True)
        path = '/api/v1/library/by-asin/B000000123'
        request = Mock(side_effect=[None, {'id': 5}, book()])
        self.assertIs(Listenarr(request).add(row), True)
        self.assertEqual(request.call_args_list, [
            call('GET', path),
            call('POST', '/api/v1/library/add', json=dict(
                metadata=dict(title='Der Turm', authors=['A. Beispiel'], asin='B000000123'),
                autoSearch=False, monitored=False)),
            call('GET', path)])

    def test_unsupported_or_already_present_is_read_only(self):
        row = Listenarr(Mock(return_value=[book()])).snapshot()[0]
        request = Mock(return_value=book())
        adapter = Listenarr(request)
        for change in (dict(ids=[]), dict(author=''), dict(title=' '), dict(ids=['gr:23']),
                       dict(ids=['asin:../1234567']), dict(ids=['asin:B000000123', 'asin:B000000124']),
                       dict(format='ebook')):
            self.assertIs(adapter.add(dict(row, **change)), False)
        request.assert_not_called()
        self.assertIs(adapter.add(row), False)
        request.assert_called_once_with('GET', '/api/v1/library/by-asin/B000000123')

    def test_uncertain_write_stops_batch(self):
        row = Listenarr(Mock(return_value=[book()])).snapshot()[0]
        for result in (None, {}, book(monitored=True), book(fileCount=1), book(asin='B000000900'), book(title='Anderes'),
                       book(authors=['Andere']), TimeoutError()):
            request = Mock(side_effect=[None, {}, result])
            with self.subTest(result=result), self.assertRaises((ValueError, TimeoutError)):
                Listenarr(request).add(row)
            self.assertEqual([c.args[0] for c in request.call_args_list], ['GET', 'POST', 'GET'])


class SourceCatalogs(unittest.TestCase):
    libraries = dict(libraries=[dict(id='reading', mediaType='book'), dict(id='other', mediaType='book'),
                                dict(id='talk', mediaType='podcast')])

    def test_abs_limits_libraries_and_detects_books_without_progress_or_file_calls(self):
        ebook = abs_item(id='j', media=dict(ebookFile={'id': 'e'},
                         metadata=dict(title='Eine Nacht', authorName='R.', isbn='0-306-40615-2')))
        request = Mock(side_effect=[self.libraries, dict(total=2, results=[abs_item(), ebook])])
        snap = Snapshot(Audiobookshelf(request, ('reading',)))
        self.assertEqual(request.call_args_list, [
            call('GET', '/api/libraries'), call('GET', '/api/libraries/reading/items',
                                               params={'limit': 100, 'page': 0})])
        self.assertEqual(snap.by_id['i']['format'], 'audiobook')
        self.assertEqual(snap.by_id['j']['format'], 'ebook')
        self.assertEqual(snap.by_id['j']['ids'], ['isbn:0306406152'])
        self.assertTrue(snap.coverage(Listenarr(Mock(return_value=[book()])).snapshot()[0]))
        self.assertFalse(any(row['automatic'] for row in snap.by_id.values()))

    def test_abs_malformed_or_partial_inventory(self):
        for result in (None, dict(total=True, results=[]), dict(total=2, results=[abs_item()]),
                       dict(total=2, results=[abs_item(), abs_item()]),
                       dict(total=1, results=[abs_item(libraryId='other')]),
                       dict(total=1, results=[abs_item(isMissing=True)])):
            with self.subTest(result=result), self.assertRaises(ValueError):
                Audiobookshelf(Mock(side_effect=[self.libraries, result]), ('reading',)).snapshot()
        for library in ('missing', '../x', 'talk'):
            with self.assertRaises(ValueError):
                Audiobookshelf(Mock(return_value=self.libraries), (library,)).snapshot()

    def test_bo_queries_only_and_scopes_without_collapsing_books(self):
        request = Mock(return_value=page(card(), card(id=4, libraryId=11), card(id=9, formats=['m4b'])))
        snap = Snapshot(BookOrbit(request, (7,)))
        request.assert_called_once_with('POST', '/api/v1/books/query', json=dict(
            sort=[dict(field='title', dir='asc')], pagination=dict(page=0, size=200), collapseSeries=False))
        self.assertEqual(set(snap.by_id), {'3', '9'})
        self.assertEqual(snap.by_id['3']['ids'], ['gr:123', 'isbn:9783161484100'])
        self.assertEqual(snap.by_id['3']['format'], 'ebook')
        self.assertEqual(snap.by_id['9']['format'], 'audiobook')

    def test_bo_requires_stable_complete_pages_and_unique_valid_ids(self):
        for bad in (page(card(id=True)), page(card(), card()), page(card(), total=3), page(card(), page=1),
                    page(card(), size=50), page(card(libraryId=None)), page(card(), total=100001),
                    page(card(status='missing')), page(card(), bookTotal=2), page(card(files=[None]))):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                BookOrbit(Mock(return_value=bad)).snapshot()
        with patch('catalog_other57.BOClient.PAGE_SIZE', 1):
            first = page(card(), size=1, total=2)
            second = page(card(id=10), size=1, total=2, page=1)
            request = Mock(side_effect=[first, second])
            self.assertEqual(len(BookOrbit(request).snapshot()), 2)
            self.assertEqual(request.call_args.kwargs['json']['pagination']['page'], 1)
            with self.assertRaises(ValueError):
                BookOrbit(Mock(side_effect=[first, dict(second, total=3)])).snapshot()

    def test_bookorbit_prefers_primary_file_and_uses_the_work_id(self):
        files = [dict(format='epub', role='primary'), dict(format='mp3', role='content')]
        request = Mock(return_value=page(card(formats=None, files=files, hardcoverId='21',
                                              hardcoverEditionId='54', providerIds={})))
        row = BookOrbit(request).snapshot()[0]
        self.assertEqual(row['format'], 'ebook')
        self.assertEqual(row['ids'], ['hc:21', 'isbn:9783161484100'])


if __name__ == '__main__':
    unittest.main()
