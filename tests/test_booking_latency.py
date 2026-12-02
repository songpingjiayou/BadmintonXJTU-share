import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import requests
import daily_book
from PlayBadminton import tz


class BookingLatencyTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.state = Path(self.directory.name) / 'state.json'
        self.client = Mock(platid='103')
        self.client.available_dates = ['2026-11-24']
        self.client.allplat = {'2026-11-24': [('court', 'Court 1', '1', '20:00-21:00', 'stock')]}
        self.client.book.return_value = (1, 'order', '20')
        self.current = tz.localize(datetime.datetime(2026, 11, 22, 8, 39, 55))

    def sleep(self, seconds):
        self.current += datetime.timedelta(seconds=seconds)

    @patch('daily_book.finish_order', return_value='confirmed')
    @patch('daily_book.assert_free_slot', return_value=True)
    @patch('daily_book.own_orders')
    def test_orders_are_checked_before_release_and_not_again_before_submit(self, orders, *_):
        events = []
        def read_orders(*args, **kwargs):
            events.append(('orders', self.current))
            return []
        orders.side_effect = read_orders
        self.client.search_date.side_effect = lambda _: events.append(('search', self.current))
        self.assertEqual(daily_book.run(self.client, {}, now=lambda: self.current,
                                       sleeper=self.sleep, state_path=self.state), 'confirmed')
        self.assertEqual(orders.call_count, 1)
        self.assertEqual(events[0][0], 'orders')
        self.assertLess(events[0][1], events[1][1])
        self.assertEqual(events[1][1].strftime('%H:%M:%S'), '08:40:00')

    @patch('daily_book.finish_order', return_value='confirmed')
    @patch('daily_book.assert_free_slot', return_value=True)
    @patch('daily_book.own_orders', side_effect=[requests.Timeout(), []])
    def test_failed_precheck_falls_back_to_live_order_check(self, orders, *_):
        self.assertEqual(daily_book.run(self.client, {}, now=lambda: self.current,
                                       sleeper=self.sleep, state_path=self.state), 'confirmed')
        self.assertEqual(orders.call_count, 2)

    def snapshot(self, price='0', received_at=100):
        self.client.slot_snapshot = {('2026-11-24', 'court'): {
            'venue_id': '103', 'status': '1', 'price': price, 'received_at': received_at}}
        return ['court', 'Court 1', '1', '20:00-21:00', 'stock', '2026-11-24']

    @patch('daily_book.time.monotonic', return_value=100)
    def test_fresh_price_snapshot_avoids_duplicate_request(self, _):
        self.assertTrue(daily_book.assert_free_slot(self.client, self.snapshot()))
        self.client.session.get.assert_not_called()

    @patch('daily_book.time.monotonic', return_value=100)
    def test_stale_price_snapshot_is_revalidated(self, _):
        court = self.snapshot(received_at=98)
        self.client.session.get.return_value.json.return_value = {
            'object': [{'id': 'court', 'status': 1, 'stock': {'price': 0}}]}
        self.assertTrue(daily_book.assert_free_slot(self.client, court))
        self.client.session.get.assert_called_once()

    @patch('daily_book.time.monotonic', return_value=100)
    def test_nonzero_cached_price_never_passes(self, _):
        with self.assertRaises(RuntimeError):
            daily_book.assert_free_slot(self.client, self.snapshot(price='5'))
        self.client.session.get.assert_not_called()


if __name__ == '__main__':
    unittest.main()
