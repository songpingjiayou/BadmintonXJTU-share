import unittest
from unittest.mock import Mock, patch

from PlayBadminton import YiDongJiaoDa


class VenueQueryTests(unittest.TestCase):
    def setUp(self):
        with patch('PlayBadminton.load_session', return_value=False):
            self.client = YiDongJiaoDa('', '', '103', '2026-11-19')
        page = Mock(text='data-date="2026-11-17" data-date="2026-11-18" data-date="2026-11-19"')
        self.rows = [
            {'id': 1, 'sname': 'Court 6', 'status': 1, 'stockid': 10,
             'stock': {'serviceid': '103', 'time_no': '09:01-10:00'}},
            {'id': 2, 'sname': 'Court 1', 'status': 2, 'stockid': 11,
             'stock': {'serviceid': '103', 'time_no': '10:00-11:00'}},
        ]
        availability = Mock()
        availability.json.return_value = {'object': self.rows}
        self.availability = availability
        self.client.session = Mock()
        self.client.session.get.side_effect = [page, availability]

    def test_requested_date_and_available_courts(self):
        result = self.client.search(2)
        self.assertEqual(list(result), ['2026-11-19'])
        self.assertEqual(len(result['2026-11-19']), 1)
        self.assertEqual(self.client.select(['9'], 2)[1], 'Court 6')
        self.assertEqual(self.client.session.get.call_args.kwargs['params'],
                         {'s_date': '2026-11-19', 'serviceid': '103'})
        self.client.session.post.assert_not_called()

    def test_rush_mode_uses_last_date_from_venue_page(self):
        self.assertEqual(list(self.client.search(1)), ['2026-11-19'])

    def test_rejects_date_outside_booking_window(self):
        self.client.date = '2024-11-29'
        with self.assertRaises(ValueError):
            self.client.search(2)
        self.assertEqual(self.client.session.get.call_count, 1)

    def test_rejects_another_venue(self):
        self.rows[0]['stock']['serviceid'] = '41'
        with self.assertRaises(RuntimeError):
            self.client.search(2)

    def test_priorities_use_actual_courts(self):
        self.client.search(2)
        self.assertEqual(self.client.select(['10', '09'], 2)[0], '1')
        self.assertEqual(self.client.select(['18'], 2), [])

    def test_search_keeps_price_from_same_availability_response(self):
        self.rows[0]['stock']['price'] = 0
        self.client.search(2)
        snapshot = self.client.slot_snapshot[('2026-11-19', '1')]
        self.assertEqual(snapshot['price'], 0)
        self.assertEqual(snapshot['venue_id'], '103')
        self.assertEqual(self.client.session.get.call_count, 2)

    def test_direct_date_query_skips_calendar_and_keeps_price_snapshot(self):
        self.rows[0]['stock'].update(price=0, s_date='2026-11-30')
        self.rows[1]['stock']['s_date'] = '2026-11-30'
        self.client.session.get.side_effect = [self.availability]
        result = self.client.search_date('2026-11-30')
        self.assertEqual(list(result), ['2026-11-30'])
        self.assertEqual(len(result['2026-11-30']), 1)
        self.client.session.get.assert_called_once_with(
            'http://202.117.17.144:8080/web/product/findOkArea.html',
            params={'s_date': '2026-11-30', 'serviceid': '103'}, allow_redirects=False)
        self.assertEqual(self.client.slot_snapshot[('2026-11-30', '1')]['price'], 0)
        self.client.session.post.assert_not_called()

    def test_direct_query_rejects_wrong_date_or_venue(self):
        for changed in ({'s_date': '2026-11-29'}, {'serviceid': '41'}):
            with self.subTest(changed=changed):
                self.rows[0]['stock'] = {'serviceid': '103', 's_date': '2026-11-30', **changed}
                self.client.session.get.side_effect = [self.availability]
                with self.assertRaises(RuntimeError):
                    self.client.search_date('2026-11-30')
        self.client.session.post.assert_not_called()

    def test_empty_direct_response_clears_previous_availability(self):
        self.client.allplat = {'2026-11-29': [('old',)]}
        self.client.slot_snapshot = {('2026-11-29', 'old'): {'price': 0}}
        self.availability.json.return_value = {'object': []}
        self.client.session.get.side_effect = [self.availability]
        self.assertEqual(self.client.search_date('2026-11-30'), {'2026-11-30': []})
        self.assertEqual(self.client.slot_snapshot, {})

    def test_direct_query_invalid_response_is_not_empty_availability(self):
        self.availability.json.return_value = {'result': '0', 'object': None}
        self.client.session.get.side_effect = [self.availability]
        with self.assertRaises(RuntimeError):
            self.client.search_date('2026-11-30')


if __name__ == '__main__':
    unittest.main()
