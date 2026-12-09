import datetime
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import requests

import daily_book
from PlayBadminton import tz


class DailyBookTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.state = Path(self.directory.name) / 'state.json'
        self.client = Mock(platid='103')
        self.client.available_dates = ['2026-11-18', '2026-11-19', '2026-11-20']
        self.client.allplat = {
            '2026-11-19': [('old', 'Court 1', '1', '20:00-21:00', '1')],
            '2026-11-20': [('morning', 'Court 2', '1', '09:00-10:00', '2'),
                           ('wanted', 'Court 6', '1', '20:01-21:00', '3')],
        }
        self.now = lambda: datetime.datetime(2026, 11, 18, 8, 40, 0, tzinfo=tz)

    @patch('daily_book.matching_order', return_value=None)
    def test_dry_run_cannot_submit(self, _):
        self.assertEqual(daily_book.run(self.client, {}, dry_run=True, state_path=self.state), 'dry_run')
        self.client.book.assert_not_called()
        self.assertFalse(self.state.exists())

    @patch('daily_book.finish_order', return_value='confirmed')
    @patch('daily_book.assert_free_slot', return_value=True)
    @patch('daily_book.matching_order', return_value=None)
    def test_today_plus_two_date_and_20_hour_booked_once(self, *_):
        # 日期以用户规则计算，不再根据页面上最远日期决定。
        self.client.available_dates = ['2026-12-31']
        self.client.book.return_value = (1, 'order-id', '20')
        result = daily_book.run(self.client, {}, now=self.now, state_path=self.state)
        self.assertEqual(result, 'confirmed')
        self.client.book.assert_called_once_with(False, ['wanted', 'Court 6', '1', '20:01-21:00', '3', '2026-11-20'], [])
        self.client.search_date.assert_called_once_with('2026-11-20')
        self.client.search.assert_not_called()
        self.assertEqual(json.loads(self.state.read_text(encoding='utf-8'))['status'], 'confirmed')

    @patch('daily_book.finish_order', return_value='confirmed')
    @patch('daily_book.assert_free_slot', return_value=True)
    @patch('daily_book.matching_order', return_value=None)
    def test_20_01_is_preferred_over_other_times(self, *_):
        for fallback_enabled in (True, False):
            with self.subTest(fallback_enabled=fallback_enabled):
                self.state.unlink(missing_ok=True)
                self.client.book.reset_mock()
                self.client.book.return_value = (1, 'order-id', '20')
                self.client.allplat = {'2026-11-20': [
                    ('later', 'Court 6', '1', '21:01-22:00', '4'),
                    ('wanted', 'Court 5', '1', '20:01-21:00', '3'),
                    ('old-preference', 'Court 6', '1', '20:00-21:00', '2'),
                    ('second-preference', 'Court 6', '1', '19:01-20:00', '1'),
                ]}
                result = daily_book.run(self.client, {'fallback_any_time': fallback_enabled},
                                        now=self.now, state_path=self.state)
                self.assertEqual(result, 'confirmed')
                self.client.book.assert_called_once_with(
                    False, ['wanted', 'Court 5', '1', '20:01-21:00', '3', '2026-11-20'], [])
                state = json.loads(self.state.read_text(encoding='utf-8'))
                self.assertFalse(state['fallback'])
                self.assertEqual(state['time'], '20:01-21:00')

    @patch('daily_book.finish_order', return_value='confirmed')
    @patch('daily_book.assert_free_slot', return_value=True)
    def test_19_01_is_second_preference_and_uses_descending_court_numbers(self, *_):
        self.client.allplat = {'2026-11-20': [
            ('later', 'Court 6', '1', '21:01-22:00', '5'),
            ('old-preference', 'Court 6', '1', '20:00-21:00', '4'),
            ('wanted1', 'Court 1', '1', '19:01-20:00', '1'),
            ('wanted6', 'Court 6', '1', '19:01-20:00', '2'),
            ('wanted4', 'Court 4', '1', '19:01-20:00', '3'),
        ]}
        for fallback_enabled in (True, False):
            with self.subTest(fallback_enabled=fallback_enabled):
                self.state.unlink(missing_ok=True)
                self.client.book.reset_mock()
                self.client.book.return_value = (1, 'order-id', '19')
                self.assertEqual(daily_book.run(self.client, {'fallback_any_time': fallback_enabled},
                                               now=self.now, state_path=self.state), 'confirmed')
                self.client.book.assert_called_once_with(
                    False, ['wanted6', 'Court 6', '1', '19:01-20:00', '2', '2026-11-20'], [])
                state = json.loads(self.state.read_text(encoding='utf-8'))
                self.assertFalse(state['fallback'])
                self.assertEqual(state['time'], '19:01-20:00')

    @patch('daily_book.finish_order', return_value='confirmed')
    @patch('daily_book.assert_free_slot', return_value=True)
    def test_20_00_is_only_available_as_fallback(self, *_):
        self.client.allplat = {'2026-11-20': [('old', 'Court 6', '1', '20:00-21:00', '2')]}
        self.client.book.return_value = (1, 'order-id', '20')
        for fallback_enabled in (False, True):
            with self.subTest(fallback_enabled=fallback_enabled):
                self.state.unlink(missing_ok=True)
                self.client.book.reset_mock()
                result = daily_book.run(self.client, {'fallback_any_time': fallback_enabled},
                                        now=self.now, sleeper=lambda _: None, state_path=self.state)
                state = json.loads(self.state.read_text(encoding='utf-8'))
                if fallback_enabled:
                    self.assertEqual(result, 'confirmed')
                    self.client.book.assert_called_once()
                    self.assertTrue(state['fallback'])
                else:
                    self.assertEqual(result, 'no_slot')
                    self.client.book.assert_not_called()
                    self.assertEqual(state['time'], '20:01-21:00')

    @patch('daily_book.matching_order', return_value=None)
    def test_target_date_handles_month_year_leap_day_and_beijing_timezone(self, _):
        cases = [
            (tz.localize(datetime.datetime(2026, 11, 28, 8, 40)), '2026-11-30'),
            (tz.localize(datetime.datetime(2026, 11, 29, 8, 40)), '2026-12-01'),
            (tz.localize(datetime.datetime(2026, 12, 30, 8, 40)), '2027-01-01'),
            (tz.localize(datetime.datetime(2028, 2, 27, 8, 40)), '2028-02-29'),
            (tz.localize(datetime.datetime(2028, 2, 28, 8, 40)), '2028-03-01'),
            (datetime.datetime(2026, 11, 28, 23, 55, tzinfo=datetime.timezone.utc), '2026-12-01'),
        ]
        self.client.allplat = {}
        for current, expected in cases:
            with self.subTest(current=current):
                self.client.search_date.reset_mock()
                self.assertEqual(daily_book.run(self.client, {}, dry_run=True, now=lambda: current,
                                               state_path=self.state), 'dry_run')
                self.client.search_date.assert_called_once_with(expected)
        self.client.search.assert_not_called()
        self.client.book.assert_not_called()

    @patch('daily_book.finish_order', return_value='confirmed')
    @patch('daily_book.assert_free_slot', return_value=True)
    @patch('daily_book.matching_order', return_value=None)
    def test_explicit_booking_failure_continues_to_next_query_round(self, *_):
        self.client.book.side_effect = [(0, 'null', 'null'), (1, 'order-id', '20')]
        self.client.last_booking_response = {'result': '0', 'message': '场地暂时不可用'}
        waits = []
        result = daily_book.run(self.client, {}, now=self.now, sleeper=waits.append, state_path=self.state)
        self.assertEqual(result, 'confirmed')
        self.assertEqual(self.client.search_date.call_count, 2)
        self.assertEqual(self.client.book.call_count, 2)
        self.assertEqual(waits, [])

    @patch('daily_book.finish_order', return_value='confirmed')
    @patch('daily_book.assert_free_slot', return_value=True)
    @patch('daily_book.matching_order', return_value=None)
    def test_occupied_slot_is_skipped_even_when_fresh_query_still_lists_it(self, *_):
        for slot in ('20:01-21:00', '18:01-19:00'):
            with self.subTest(slot=slot):
                self.state.unlink(missing_ok=True)
                self.client.book.reset_mock()
                self.client.search_date.reset_mock()
                self.client.allplat['2026-11-20'] = [
                    (str(n), f'Court {n}', '1', slot, str(n)) for n in [1, 4, 6]]
                def book(is_email, court, info):
                    if self.client.book.call_count == 1:
                        self.client.last_booking_response = {'result': '0', 'message': '已被预订'}
                        # 模拟库存滞后，连场次 ID 变化也不能重试同一场地和时段。
                        self.client.allplat['2026-11-20'][-1] = ('new-id', 'Court 6', '1', slot, 'new-stock')
                        return 0, 'null', 'null'
                    return 1, 'order-id', '20'
                self.client.book.side_effect = book
                waits = []
                self.assertEqual(daily_book.run(self.client, {}, now=self.now, sleeper=waits.append,
                                               state_path=self.state), 'confirmed')
                self.assertEqual([call.args[1][1] for call in self.client.book.call_args_list],
                                 ['Court 6', 'Court 4'])
                self.assertEqual(self.client.search_date.call_count, 2)
                self.assertEqual(waits, [])

    @patch('daily_book.finish_order', return_value='confirmed')
    @patch('daily_book.assert_free_slot', return_value=True)
    @patch('daily_book.matching_order', return_value=None)
    def test_occupied_slot_does_not_exclude_same_court_at_other_times(self, *_):
        self.client.allplat['2026-11-20'] = [
            ('20', 'Court 6', '1', '20:01-21:00', '20'),
            ('19', 'Court 6', '1', '19:01-20:00', '19')]
        self.client.last_booking_response = {'result': 0, 'message': '已被预约！'}
        self.client.book.side_effect = [(0, 'null', 'null'), (1, 'order-id', '19')]
        self.assertEqual(daily_book.run(self.client, {}, now=self.now, sleeper=lambda _: None,
                                       state_path=self.state), 'confirmed')
        self.assertEqual([call.args[1][3] for call in self.client.book.call_args_list],
                         ['20:01-21:00', '19:01-20:00'])
        self.assertFalse(json.loads(self.state.read_text(encoding='utf-8'))['fallback'])

    @patch('daily_book.assert_free_slot', return_value=True)
    @patch('daily_book.matching_order', return_value=None)
    def test_only_occupied_candidate_is_not_submitted_again_in_later_rounds(self, *_):
        self.client.last_booking_response = {'result': '0', 'message': '已被预订'}
        self.client.book.return_value = (0, 'null', 'null')
        waits = []
        self.assertEqual(daily_book.run(self.client, {'fallback_any_time': False}, now=self.now,
                                       sleeper=waits.append, state_path=self.state), 'no_slot')
        self.client.book.assert_called_once()
        self.assertEqual(self.client.search_date.call_count, 10)
        self.assertEqual(waits, [1] * 8)

    @patch('daily_book.finish_order', return_value='confirmed')
    @patch('daily_book.assert_free_slot', return_value=True)
    @patch('daily_book.matching_order', return_value=None)
    def test_generic_network_failure_does_not_mark_slot_occupied(self, *_):
        self.client.last_booking_response = {'result': '0', 'message': '网络有误，请稍后重新预订'}
        self.client.book.side_effect = [(0, 'null', 'null'), (1, 'order-id', '20')]
        self.assertEqual(daily_book.run(self.client, {}, now=self.now, sleeper=lambda _: None,
                                       state_path=self.state), 'confirmed')
        self.assertEqual(self.client.book.call_count, 2)
        self.assertEqual(self.client.book.call_args_list[0].args[1], self.client.book.call_args_list[1].args[1])

    @patch('daily_book.assert_free_slot', return_value=True)
    @patch('daily_book.matching_order', return_value=None)
    def test_declined_booking_refreshes_once_then_empty_queries_keep_one_second_wait(self, *_):
        def decline(*args):
            self.client.allplat['2026-11-20'] = []
            return 0, 'null', 'null'
        self.client.book.side_effect = decline
        waits = []
        result = daily_book.run(self.client, {}, now=self.now, sleeper=waits.append, state_path=self.state)
        self.assertEqual(result, 'no_slot')
        self.assertEqual(self.client.search_date.call_count, 10)
        self.client.book.assert_called_once()
        self.assertEqual(waits, [1] * 8)

    @patch('daily_book.assert_free_slot', return_value=True)
    @patch('daily_book.matching_order', return_value=None)
    def test_uncertain_submission_stops_without_immediate_retry(self, *_):
        self.client.book.side_effect = requests.ReadTimeout()
        waits = []
        with self.assertRaises(requests.ReadTimeout):
            daily_book.run(self.client, {}, now=self.now, sleeper=waits.append, state_path=self.state)
        self.assertEqual(self.client.search_date.call_count, 1)
        self.client.book.assert_called_once()
        self.assertEqual(waits, [])
        self.assertEqual(json.loads(self.state.read_text(encoding='utf-8'))['status'], 'uncertain')

    @patch('daily_book.finish_order', return_value='confirmed')
    @patch('daily_book.assert_free_slot', return_value=True)
    @patch('daily_book.matching_order', return_value=None)
    def test_availability_rate_limit_still_honors_retry_after(self, *_):
        response = requests.Response()
        response.status_code = 429
        response.headers['Retry-After'] = '7'
        self.client.search_date.side_effect = [requests.HTTPError(response=response), None]
        self.client.book.return_value = (1, 'order-id', '20')
        waits = []
        result = daily_book.run(self.client, {}, now=self.now, sleeper=waits.append, state_path=self.state)
        self.assertEqual(result, 'confirmed')
        self.assertEqual(self.client.search_date.call_count, 2)
        self.assertEqual(waits, [7])

    @patch('daily_book.matching_order')
    def test_local_confirmed_reservation_prevents_duplicate_without_network_check(self, matching):
        self.state.write_text(json.dumps({'target_date': '2026-11-20', 'venue_id': '103', 'status': 'confirmed'}))
        self.assertEqual(daily_book.run(self.client, {}, now=self.now, state_path=self.state), 'duplicate_blocked')
        matching.assert_not_called()
        self.client.search_date.assert_not_called()
        self.client.book.assert_not_called()

    @patch('daily_book.matching_order', return_value=None)
    def test_uncertain_previous_attempt_is_not_repeated(self, _):
        self.state.write_text(json.dumps({'target_date': '2026-11-20', 'venue_id': '103', 'status': 'uncertain'}))
        self.assertEqual(daily_book.run(self.client, {}, now=self.now, state_path=self.state), 'duplicate_blocked')
        self.client.book.assert_not_called()

    def test_cannot_book_outside_release_window(self):
        now = lambda: self.now().replace(hour=15)
        with self.assertRaises(RuntimeError):
            daily_book.scheduled_login_options(now())
        self.client.book.assert_not_called()

    def test_scheduled_login_budget_runs_until_0842(self):
        options = daily_book.scheduled_login_options(self.now().replace(minute=39))
        self.assertEqual(options['max_seconds'], 180)
        self.assertEqual(options['retry_interval'], 2)
        self.assertTrue(options['retry_not_ready'])
        self.assertEqual(options['release_in_seconds'], 60)
        self.assertGreaterEqual(options['max_attempts'], int(options['max_seconds'] / 0.5))

    def test_scheduled_login_passes_release_offset_when_started_late(self):
        options = daily_book.scheduled_login_options(self.now().replace(second=1))
        self.assertEqual(options['release_in_seconds'], -1)
        self.assertEqual(options['max_seconds'], 119)
        with self.assertRaises(RuntimeError):
            daily_book.scheduled_login_options(self.now().replace(minute=42))

    def test_0835_start_has_full_warmup_window(self):
        options = daily_book.scheduled_login_options(self.now().replace(minute=35))
        self.assertEqual(options['max_seconds'], 420)
        self.assertGreaterEqual(options['max_attempts'] * options['retry_interval'], 420)
        with self.assertRaises(RuntimeError):
            daily_book.scheduled_login_options(self.now().replace(minute=34))

    @patch('daily_book.finish_order', return_value='confirmed')
    @patch('daily_book.assert_free_slot', return_value=True)
    @patch('daily_book.matching_order', return_value=None)
    def test_prepared_login_never_books_before_0840(self, *_):
        current = [self.now().replace(minute=35, second=0)]
        def sleep(seconds):
            current[0] += datetime.timedelta(seconds=seconds)
        def book(*args):
            self.assertGreaterEqual(current[0], self.now())
            return 1, 'order-id', '20'
        self.client.book.side_effect = book
        self.assertEqual(daily_book.run(self.client, {}, now=lambda: current[0],
                                       sleeper=sleep, state_path=self.state), 'confirmed')

    @patch('daily_book.matching_order', return_value=None)
    def test_no_slot_stops_after_ten_total_queries(self, _):
        self.client.allplat['2026-11-20'] = []
        waits = []
        result = daily_book.run(self.client, {}, now=self.now, sleeper=waits.append, state_path=self.state)
        self.assertEqual(result, 'no_slot')
        self.assertEqual(self.client.search_date.call_count, 10)
        self.assertTrue(all(call.args == ('2026-11-20',) for call in self.client.search_date.call_args_list))
        self.assertEqual(waits, [1] * 9)
        self.client.book.assert_not_called()

    def test_temporary_query_errors_also_count_toward_ten_rounds(self):
        self.client.search_date.side_effect = requests.Timeout()
        waits = []
        result = daily_book.run(self.client, {}, now=self.now, sleeper=waits.append, state_path=self.state)
        self.assertEqual(result, 'query_failed')
        self.assertEqual(self.client.search_date.call_count, 10)
        self.assertEqual(waits, [1] * 9)
        self.client.book.assert_not_called()

    @patch('daily_book.finish_order', return_value='confirmed')
    @patch('daily_book.assert_free_slot', return_value=True)
    @patch('daily_book.matching_order', return_value=None)
    def test_query_rounds_can_cross_0842_and_book_on_tenth_round(self, *_):
        current = [self.now().replace(minute=41, second=58)]
        wanted = self.client.allplat['2026-11-20'][-1]
        self.client.allplat['2026-11-20'] = []
        def search(mode):
            current[0] += datetime.timedelta(seconds=2)
            if self.client.search_date.call_count == 10:
                self.client.allplat['2026-11-20'] = [wanted]
        def sleep(seconds):
            current[0] += datetime.timedelta(seconds=seconds)
        self.client.search_date.side_effect = search
        self.client.book.return_value = (1, 'order-id', '20')
        result = daily_book.run(self.client, {}, now=lambda: current[0], sleeper=sleep, state_path=self.state)
        self.assertEqual(result, 'confirmed')
        self.assertEqual(self.client.search_date.call_count, 10)
        self.client.book.assert_called_once()
        self.assertGreater(current[0], self.now().replace(minute=42))

    @patch('daily_book.finish_order', return_value='confirmed')
    @patch('daily_book.assert_free_slot', return_value=True)
    @patch('daily_book.matching_order', return_value=None)
    def test_alternative_is_booked_immediately_when_preferred_is_absent(self, *_):
        afternoon = ('afternoon', 'Court 2', '1', '14:00-15:00', '2')
        self.client.allplat['2026-11-20'] = [afternoon]
        def book(*args):
            self.assertEqual(self.client.search_date.call_count, 1)
            return 1, 'afternoon-order', '14'
        self.client.book.side_effect = book
        result = daily_book.run(self.client, {}, now=self.now, sleeper=lambda _: None, state_path=self.state)
        self.assertEqual(result, 'confirmed')
        self.client.book.assert_called_once_with(False, list(afternoon) + ['2026-11-20'], [])
        state = json.loads(self.state.read_text(encoding='utf-8'))
        self.assertEqual(state['time'], '14:00-15:00')
        self.assertTrue(state['fallback'])

    @patch('daily_book.finish_order', return_value='confirmed')
    @patch('daily_book.assert_free_slot', return_value=True)
    @patch('daily_book.matching_order', return_value=None)
    def test_preferred_in_same_round_wins_over_alternative(self, *_):
        wanted = self.client.allplat['2026-11-20'][-1]
        self.client.book.return_value = (1, 'evening-order', '20')
        self.assertEqual(daily_book.run(self.client, {}, now=self.now, sleeper=lambda _: None,
                                       state_path=self.state), 'confirmed')
        self.assertEqual(self.client.search_date.call_count, 1)
        self.assertEqual(self.client.book.call_args.args[1][3], '20:01-21:00')

    @patch('daily_book.finish_order', return_value='confirmed')
    @patch('daily_book.assert_free_slot', side_effect=[False, True])
    @patch('daily_book.matching_order', return_value=None)
    def test_unavailable_candidate_falls_back_in_same_round(self, *_):
        self.client.allplat['2026-11-20'].append(('afternoon', 'Court 3', '1', '14:00-15:00', '3'))
        self.client.book.return_value = (1, 'afternoon-order', '14')
        self.assertEqual(daily_book.run(self.client, {}, now=self.now, sleeper=lambda _: None,
                                       state_path=self.state), 'confirmed')
        self.assertEqual(self.client.search_date.call_count, 1)
        self.client.book.assert_called_once()
        self.assertEqual(self.client.book.call_args.args[1][3], '14:00-15:00')

    @patch('daily_book.finish_order', return_value='confirmed')
    @patch('daily_book.assert_free_slot', return_value=True)
    @patch('daily_book.matching_order', return_value=None)
    def test_evening_fallback_wins_over_afternoon_and_morning(self, *_):
        self.client.allplat['2026-11-20'] = [
            ('morning', 'Court 1', '1', '08:00-09:00', '1'),
            ('afternoon', 'Court 1', '1', '14:00-15:00', '2'),
            ('evening18', 'Court 1', '1', '18:00-19:00', '3'),
            ('evening21', 'Court 1', '1', '21:00-22:00', '4'),
            ('evening19', 'Court 1', '1', '19:00-20:00', '5')]
        self.client.book.return_value = (1, 'evening-order', '21')
        self.assertEqual(daily_book.run(self.client, {}, now=self.now, sleeper=lambda _: None,
                                       state_path=self.state), 'confirmed')
        self.assertEqual(self.client.book.call_args.args[1][3], '21:00-22:00')
        self.assertEqual(self.client.search_date.call_count, 1)

    def test_fallback_times_are_sorted_from_latest_to_earliest(self):
        slots = [('a', 'Court 1', '1', time, '1') for time in
                 ['14:00-15:00', '19:00-20:00', '21:00-22:00', '18:00-19:00', '16:01-17:00']]
        ordered = sorted(slots, key=daily_book.fallback_priority)
        self.assertEqual([court[3] for court in ordered],
                         ['21:00-22:00', '19:00-20:00', '18:00-19:00', '16:01-17:00', '14:00-15:00'])

    @patch('daily_book.finish_order', return_value='confirmed')
    @patch('daily_book.assert_free_slot', return_value=True)
    @patch('daily_book.matching_order', return_value=None)
    def test_preferred_time_chooses_highest_court_number(self, *_):
        self.client.allplat['2026-11-20'] = [
            (str(n), f'Court {n}', '1', '20:01-21:00', str(n)) for n in [1, 4, 6, 2]]
        self.client.book.return_value = (1, 'order', '20')
        self.assertEqual(daily_book.run(self.client, {}, now=self.now, state_path=self.state), 'confirmed')
        self.assertEqual(self.client.book.call_args.args[1][1], 'Court 6')

    def test_fallback_court_numbers_are_numeric_descending_within_same_time(self):
        slots = [(str(n), f'Court {n}', '1', '21:00-22:00', str(n)) for n in [1, 2, 10, 6]]
        ordered = sorted(slots, key=daily_book.fallback_priority)
        self.assertEqual([c[1] for c in ordered], ['Court 10', 'Court 6', 'Court 2', 'Court 1'])

    @patch('daily_book.matching_order', return_value=None)
    def test_morning_only_never_books(self, _):
        self.client.allplat['2026-11-20'] = [('morning', 'Court 1', '1', '08:00-09:00', '1')]
        self.assertEqual(daily_book.run(self.client, {}, now=self.now, sleeper=lambda _: None,
                                       state_path=self.state), 'no_slot')
        self.client.book.assert_not_called()
        self.assertEqual(self.client.search_date.call_count, 10)

    def test_alternatives_exclude_past_and_started_slots(self):
        current = self.now().replace(hour=11)
        slots = [('past', 'Court 1', '1', '09:00-10:00', '1'),
                 ('started', 'Court 2', '1', '10:00-12:00', '2'),
                 ('future', 'Court 3', '1', '14:00-15:00', '3')]
        selected = daily_book.future_courts(slots, '2026-11-18', current)
        self.assertEqual([row[0] for row in selected], ['future'])

    @patch('daily_book.own_orders')
    def test_existing_morning_order_also_prevents_second_booking(self, orders):
        orders.return_value = [{'status': 1, 'orderid': 'morning', 'orderdetail': [
            {'service': {'id': '103'}, 'stock': {'s_date': '2026-11-20', 'time_no': '09:00-10:00'}}]}]
        self.assertEqual(daily_book.matching_order(self.client, '2026-11-20')['orderid'], 'morning')


if __name__ == '__main__':
    unittest.main()
