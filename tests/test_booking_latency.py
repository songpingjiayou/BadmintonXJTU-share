import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import daily_book
from PlayBadminton import YiDongJiaoDa, tz


class BookingLatencyTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.state = Path(self.directory.name) / 'state.json'
        self.client = Mock(platid='103')
        self.client.available_dates = ['2026-11-24']
        self.client.allplat = {'2026-11-24': [('court', 'Court 1', '1', '20:01-21:00', 'stock')]}
        self.client.slot_snapshot = {('2026-11-24', 'court'): {
            'venue_id': '103', 'status': '1', 'price': 0, 'received_at': 0}}
        self.client.book.return_value = (1, 'order', '20')
        self.current = tz.localize(datetime.datetime(2026, 11, 22, 8, 39, 55))

    def sleep(self, seconds):
        self.current += datetime.timedelta(seconds=seconds)

    @patch('daily_book.finish_order', return_value='confirmed')
    @patch('daily_book.own_orders', side_effect=AssertionError('No pre-submit order requests'))
    def test_waits_for_release_then_books_without_remote_order_or_inventory_recheck(self, orders, *_):
        events = []
        def book(*args):
            orders.assert_not_called()
            self.client.session.get.assert_not_called()
            events.append(('book', self.current))
            return 1, 'order', '20'
        self.client.book.side_effect = book
        self.client.search_date.side_effect = lambda _: events.append(('search', self.current))
        self.assertEqual(daily_book.run(self.client, {}, now=lambda: self.current,
                                       sleeper=self.sleep, state_path=self.state), 'confirmed')
        orders.assert_not_called()
        self.assertEqual([event[0] for event in events], ['search', 'book'])
        self.assertEqual(events[0][1].strftime('%H:%M:%S'), '08:40:00')
        self.assertEqual(events[0][1], events[1][1])

    @patch('daily_book.own_orders')
    def test_actual_inventory_query_is_the_only_http_read_before_booking(self, orders):
        self.current = self.current.replace(second=59, microsecond=375000)
        with patch('PlayBadminton.load_session', return_value=False):
            client = YiDongJiaoDa('test-user', 'test-password', '103')
        client.session = Mock()
        client.session.get.return_value.json.return_value = {'object': [
            {'id': 'court', 'sname': 'Court 6', 'status': 1, 'stockid': 'stock',
             'stock': {'serviceid': '103', 's_date': '2026-11-24',
                       'time_no': '20:01-21:00', 'price': 0}}]}
        events = []
        def book(*args):
            orders.assert_not_called()
            self.assertEqual(client.session.get.call_count, 1)
            events.append('book')
            return 1, 'order', '20'
        def confirmed_orders(*args):
            events.append('confirm')
            return [{'orderid': 'order', 'status': 1, 'price': 0}]
        client.book = Mock(side_effect=book)
        orders.side_effect = confirmed_orders
        self.assertEqual(daily_book.run(client, {}, now=lambda: self.current,
                                       sleeper=self.sleep, state_path=self.state), 'confirmed')
        client.session.get.assert_called_once_with(
            'http://202.117.17.144:8080/web/product/findOkArea.html',
            params={'s_date': '2026-11-24', 'serviceid': '103'}, allow_redirects=False)
        client.book.assert_called_once()
        self.assertEqual(events, ['book', 'confirm'])
        self.assertEqual(self.current.strftime('%H:%M:%S'), '08:40:00')

    def snapshot(self, price='0', received_at=100):
        self.client.slot_snapshot = {('2026-11-24', 'court'): {
            'venue_id': '103', 'status': '1', 'price': price, 'received_at': received_at}}
        return ['court', 'Court 1', '1', '20:01-21:00', 'stock', '2026-11-24']

    @patch('daily_book.time.monotonic', return_value=100)
    def test_fresh_price_snapshot_avoids_duplicate_request(self, _):
        self.assertTrue(daily_book.assert_free_slot(self.client, self.snapshot()))
        self.client.session.get.assert_not_called()

    @patch('daily_book.time.monotonic', return_value=100)
    def test_price_snapshot_is_used_without_second_request_even_after_one_second(self, _):
        court = self.snapshot(received_at=98)
        self.assertTrue(daily_book.assert_free_slot(self.client, court))
        self.client.session.get.assert_not_called()

    def test_missing_snapshot_does_not_trigger_inventory_request(self):
        court = self.snapshot()
        self.client.slot_snapshot = {}
        with self.assertRaises(RuntimeError):
            daily_book.assert_free_slot(self.client, court)
        self.client.session.get.assert_not_called()

    def test_wrong_venue_snapshot_cannot_be_submitted(self):
        court = self.snapshot()
        self.client.slot_snapshot[(court[-1], court[0])]['venue_id'] = '41'
        with self.assertRaises(RuntimeError):
            daily_book.assert_free_slot(self.client, court)
        self.client.session.get.assert_not_called()

    def test_unavailable_snapshot_is_skipped_without_request(self):
        court = self.snapshot()
        self.client.slot_snapshot[(court[-1], court[0])]['status'] = '2'
        self.assertFalse(daily_book.assert_free_slot(self.client, court))
        self.client.session.get.assert_not_called()

    @patch('daily_book.time.monotonic', return_value=100)
    def test_nonzero_cached_price_never_passes(self, _):
        for price in ('5', None):
            with self.subTest(price=price), self.assertRaises(RuntimeError):
                daily_book.assert_free_slot(self.client, self.snapshot(price=price))
        self.client.session.get.assert_not_called()


if __name__ == '__main__':
    unittest.main()
