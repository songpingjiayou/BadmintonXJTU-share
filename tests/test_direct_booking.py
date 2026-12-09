import datetime
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import requests

import direct_book
from PlayBadminton import tz


class DirectBookingTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.state = Path(self.directory.name) / 'state.json'
        self.current = tz.localize(datetime.datetime(2026, 12, 9, 8, 39, 58, 500000))
        self.client = Mock(platid='103')
        self.client.prepare_booking_candidates.return_value = [
            (str(n), f'Court {n}', '2', '18:01-19:00', '100') for n in (1, 4, 6)]
        self.client.book.return_value = (1, 'order', '18')
        self.waits = []

    def sleep(self, seconds):
        self.waits.append((self.current, seconds))
        self.current += datetime.timedelta(seconds=seconds)

    def run_direct(self, **kwargs):
        return direct_book.run(self.client, now=lambda: self.current, sleeper=self.sleep,
                               state_path=self.state, **kwargs)

    @patch('direct_book.finish_order', return_value='confirmed')
    def test_prepares_once_before_release_then_submits_without_availability_queries(self, confirm):
        events = []
        candidates = self.client.prepare_booking_candidates.return_value
        def prepare(*args):
            events.append(('prepare', self.current))
            return candidates
        def book(*args):
            events.append(('book', self.current))
            confirm.assert_not_called()
            self.client.search_date.assert_not_called()
            return 1, 'order', '18'
        self.client.prepare_booking_candidates.side_effect = prepare
        self.client.book.side_effect = book
        self.assertEqual(self.run_direct(), 'confirmed')
        self.client.prepare_booking_candidates.assert_called_once_with('2026-12-11')
        self.client.book.assert_called_once_with(
            False, ['6', 'Court 6', '2', '18:01-19:00', '100', '2026-12-11'], [])
        self.assertLess(events[0][1], events[1][1])
        self.assertEqual(events[1][1].strftime('%H:%M:%S'), '08:40:00')
        self.client.search_date.assert_not_called()
        self.client.session.get.assert_not_called()
        state = json.loads(self.state.read_text(encoding='utf-8'))
        self.assertEqual(state['booking_mode'], 'direct_18')
        self.assertEqual(state['time'], '18:01-19:00')

    @patch('direct_book.finish_order', return_value='confirmed')
    def test_explicit_decline_moves_to_next_prepared_court_without_wait_or_query(self, _):
        self.client.book.side_effect = [(0, 'null', 'null'), (1, 'order', '18')]
        self.assertEqual(self.run_direct(), 'confirmed')
        self.assertEqual([call.args[1][1] for call in self.client.book.call_args_list], ['Court 6', 'Court 4'])
        self.client.prepare_booking_candidates.assert_called_once()
        self.client.search_date.assert_not_called()
        self.assertTrue(all(start.hour == 8 and start.minute == 39 for start, _ in self.waits))

    def test_all_six_courts_are_attempted_only_once_in_descending_order(self):
        self.client.prepare_booking_candidates.return_value = [
            (str(n), f'Court {n}', '2', '18:01-19:00', '100') for n in range(1, 7)]
        self.client.book.return_value = (0, 'null', 'null')
        self.assertEqual(self.run_direct(), 'not_booked')
        self.assertEqual([call.args[1][1] for call in self.client.book.call_args_list],
                         [f'Court {n}' for n in range(6, 0, -1)])
        self.client.prepare_booking_candidates.assert_called_once()
        self.client.search_date.assert_not_called()

    def test_ambiguous_submission_stops_before_trying_another_court(self):
        self.client.book.side_effect = requests.ReadTimeout()
        with self.assertRaises(requests.ReadTimeout):
            self.run_direct()
        self.client.book.assert_called_once()
        self.assertEqual(json.loads(self.state.read_text(encoding='utf-8'))['status'], 'uncertain')

    def test_local_confirmed_record_blocks_duplicate_before_loading_identifiers(self):
        self.state.write_text(json.dumps({'target_date': '2026-12-11', 'venue_id': '103', 'status': 'confirmed'}))
        self.assertEqual(self.run_direct(), 'duplicate_blocked')
        self.client.prepare_booking_candidates.assert_not_called()
        self.client.book.assert_not_called()

    def test_missing_identifiers_do_not_guess_any_slots(self):
        self.client.prepare_booking_candidates.return_value = []
        self.assertEqual(self.run_direct(), 'no_target_slot')
        self.client.book.assert_not_called()

    @patch('direct_book.finish_order', return_value='confirmed')
    def test_other_times_are_tried_after_all_preferred_courts_fail(self, _):
        self.client.prepare_booking_candidates.return_value = [
            ('19', 'Court 6', '1', '19:01-20:00', '19'),
            ('20', 'Court 6', '1', '20:01-21:00', '20'),
            ('18a', 'Court 6', '2', '18:01-19:00', '18'),
            ('18b', 'Court 4', '2', '18:01-19:00', '18'),
            ('14', 'Court 6', '1', '14:00-15:00', '14'),
            ('9', 'Court 6', '1', '09:00-10:00', '9'),
        ]
        self.client.book.side_effect = [(0, 'null', 'null'), (0, 'null', 'null'), (1, 'order', '20')]
        self.assertEqual(self.run_direct(), 'confirmed')
        self.assertEqual([(call.args[1][1], call.args[1][3]) for call in self.client.book.call_args_list],
                         [('Court 6', '18:01-19:00'), ('Court 4', '18:01-19:00'), ('Court 6', '20:01-21:00')])
        self.client.search_date.assert_not_called()
        state = json.loads(self.state.read_text(encoding='utf-8'))
        self.assertTrue(state['fallback'])
        self.assertEqual(state['time'], '20:01-21:00')

    @patch('direct_book.finish_order', return_value='confirmed')
    def test_without_preferred_metadata_fallback_is_submitted(self, _):
        self.client.prepare_booking_candidates.return_value = [
            ('19', 'Court 6', '1', '19:01-20:00', '19'),
            ('20', 'Court 6', '1', '20:01-21:00', '20'),
        ]
        self.assertEqual(self.run_direct(), 'confirmed')
        self.client.book.assert_called_once_with(
            False, ['20', 'Court 6', '1', '20:01-21:00', '20', '2026-12-11'], [])

    def test_failed_preparation_stops_without_submitting(self):
        self.client.prepare_booking_candidates.side_effect = requests.Timeout()
        with self.assertRaises(requests.Timeout):
            self.run_direct()
        self.client.book.assert_not_called()
        self.assertEqual(json.loads(self.state.read_text(encoding='utf-8'))['status'], 'preparation_failed')

    def test_dry_run_reads_metadata_but_never_submits_or_changes_order_state(self):
        self.assertEqual(self.run_direct(dry_run=True), 'dry_run')
        self.client.prepare_booking_candidates.assert_called_once()
        self.client.book.assert_not_called()
        self.assertFalse(self.state.exists())

    @patch('direct_book.run', return_value='dry_run')
    @patch('direct_book.write_state')
    @patch('direct_book.globalLogger._init')
    @patch('direct_book.YiDongJiaoDa')
    @patch('direct_book.userInfoRead', return_value={'username': 'test-user', 'pwd': 'test-password', 'venue_id': '103'})
    def test_entry_point_uses_direct_mode(self, config, factory, logger, state, run):
        with patch('sys.argv', ['direct_book.py', '--dry-run']):
            self.assertEqual(direct_book.main(), 0)
        run.assert_called_once_with(factory.return_value, dry_run=True)
