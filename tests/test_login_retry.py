import unittest
from unittest.mock import Mock, patch

import requests

from campus_login import MFARequired, VenueRestricted, error_details, login_with_retry
from test_campus_login import page_response


def http_error(status, retry_after=None):
    response = requests.Response()
    response.status_code = status
    response.url = 'https://login.xjtu.edu.cn/cas/login?service=secret-ticket'
    response.request = requests.Request('POST', response.url, data={'password': 'secret-password'}).prepare()
    if retry_after:
        response.headers['Retry-After'] = retry_after
    return requests.HTTPError('secret-error-text', response=response)


class LoginRetryTests(unittest.TestCase):
    def setUp(self):
        self.elapsed = 0
        self.sleeps = []

    def sleep(self, seconds):
        self.elapsed += seconds
        self.sleeps.append(seconds)

    def invoke(self, **kwargs):
        return login_with_retry(object(), 'user', 'password', '103',
                                sleeper=self.sleep, clock=lambda: self.elapsed, **kwargs)

    @patch('campus_login.login')
    def test_transient_errors_retry_and_recover(self, login):
        login.side_effect = [http_error(503), requests.Timeout(), 'identity']
        report = {}
        self.assertEqual(self.invoke(report=report), 'identity')
        self.assertEqual(self.sleeps, [2, 4])
        self.assertEqual(report['attempts'], 3)
        self.assertEqual(report['status'], 'authenticated')
        self.assertNotIn('error', report)

    @patch('campus_login.login')
    def test_attempts_are_bounded(self, login):
        login.side_effect = http_error(502)
        with self.assertRaises(requests.HTTPError):
            self.invoke(max_attempts=3)
        self.assertEqual(login.call_count, 3)
        self.assertEqual(self.sleeps, [2, 4])

    @patch('campus_login.login')
    def test_authentication_rejection_is_not_retried(self, login):
        login.side_effect = http_error(401)
        with self.assertRaises(requests.HTTPError):
            self.invoke()
        self.assertEqual(login.call_count, 1)
        self.assertEqual(self.sleeps, [])

    @patch('campus_login.login')
    def test_mfa_is_not_retried(self, login):
        login.side_effect = MFARequired('verification required')
        report = {}
        with self.assertRaises(MFARequired):
            self.invoke(report=report)
        self.assertEqual(login.call_count, 1)
        self.assertEqual(report['status'], 'mfa_required')

    @patch('campus_login.login')
    def test_interactive_challenge_is_not_resent(self, login):
        login.side_effect = http_error(503)
        with self.assertRaises(requests.HTTPError):
            self.invoke(mfa_method='sms', code_reader=lambda _: 'unused')
        self.assertEqual(login.call_count, 1)

    @patch('campus_login.login')
    def test_retry_after_is_respected(self, login):
        login.side_effect = [http_error(429, '12'), 'identity']
        self.assertEqual(self.invoke(), 'identity')
        self.assertEqual(self.sleeps, [12])

    @patch('campus_login.login')
    def test_retry_after_exceeding_budget_stops(self, login):
        login.side_effect = http_error(429, '120')
        with self.assertRaises(requests.HTTPError):
            self.invoke(max_seconds=90)
        self.assertEqual(login.call_count, 1)
        self.assertEqual(self.sleeps, [])

    @patch('campus_login.login')
    def test_release_boundary_shortens_retry_wait(self, login):
        # 对应今天 08:39:58.981 失败，不能再固定睡 2 秒。
        login.side_effect = [requests.Timeout(), requests.Timeout(), requests.Timeout(), 'identity']
        self.assertEqual(self.invoke(release_in_seconds=1.019), 'identity')
        self.assertEqual(self.sleeps[:2], [0.5, 0.5])
        self.assertAlmostEqual(self.sleeps[2], 0.019)
        self.assertAlmostEqual(self.elapsed, 1.019)

    def test_slow_requests_before_release_do_not_keep_fifteen_second_timeout(self):
        session = Mock()
        starts, timeouts = [], []
        release_at = 17  # 08:39:43 开始，08:40 才返回有效场馆身份。
        def get(url, **kwargs):
            starts.append(self.elapsed)
            timeouts.append(kwargs['timeout'])
            if self.elapsed < release_at:
                self.elapsed += kwargs['timeout']
                raise requests.ReadTimeout()
            return page_response(url, '<input id="userno" value="test-user">')
        session.get.side_effect = get
        report = {}
        with patch('campus_login.time.monotonic', side_effect=lambda: self.elapsed):
            identity = login_with_retry(
                session, 'user', 'password', '103', release_in_seconds=release_at,
                max_attempts=100, max_seconds=137, retry_interval=2,
                sleeper=self.sleep, clock=lambda: self.elapsed, report=report)
        self.assertEqual(identity, 'test-user')
        self.assertEqual(timeouts[0], 5)
        self.assertTrue(all(t <= 1 for start, t in zip(starts, timeouts) if start >= 7))
        self.assertEqual(starts[-1], release_at)
        self.assertEqual(report['elapsed_seconds'], release_at)
        session.post.assert_not_called()

    @patch('campus_login.login')
    def test_new_process_started_after_release_uses_short_retry(self, login):
        login.side_effect = [requests.Timeout(), 'identity']
        self.assertEqual(self.invoke(release_in_seconds=-1), 'identity')
        self.assertEqual(self.sleeps, [0.5])

    @patch('campus_login.login')
    def test_release_timing_never_shortens_server_retry_after(self, login):
        login.side_effect = [http_error(429, '12'), 'identity']
        self.assertEqual(self.invoke(release_in_seconds=1), 'identity')
        self.assertEqual(self.sleeps, [12])

    @patch('campus_login.login')
    def test_critical_window_returns_to_regular_wait_after_ten_seconds(self, login):
        login.side_effect = [requests.Timeout(), 'identity']
        self.assertEqual(self.invoke(release_in_seconds=-11, retry_interval=2), 'identity')
        self.assertEqual(self.sleeps, [2])

    def test_diagnostics_do_not_expose_query_password_or_error_text(self):
        details = error_details(http_error(503))
        self.assertEqual(details['http_status'], 503)
        self.assertEqual(details['method'], 'POST')
        self.assertEqual(details['endpoint'], 'https://login.xjtu.edu.cn/cas/login')
        self.assertNotIn('secret', str(details))

    @patch('campus_login.login')
    def test_scheduled_login_keeps_waiting_across_0840(self, login):
        # 从 08:39 开始，前一分钟入口持续 404，08:40 才开放。
        def gated_login(*args, **kwargs):
            if self.elapsed < 60:
                raise http_error(404)
            return 'identity'
        login.side_effect = gated_login
        report = {}
        self.assertEqual(self.invoke(report=report, max_attempts=180, max_seconds=180,
                                     retry_interval=2, retry_not_ready=True), 'identity')
        self.assertEqual(self.elapsed, 60)
        self.assertEqual(report['attempts'], 31)

    @patch('campus_login.login')
    def test_scheduled_mode_still_stops_on_password_rejection(self, login):
        login.side_effect = http_error(401)
        with self.assertRaises(requests.HTTPError):
            self.invoke(retry_not_ready=True, max_attempts=180, release_in_seconds=1)
        self.assertEqual(login.call_count, 1)

    def test_http_200_error_page_after_oauth_keeps_retrying(self):
        from unittest.mock import Mock
        page = page_response('http://202.117.17.144:8080/errorpage.html', '<p>暂时不可用</p>')
        home = page_response('http://202.117.17.144:8080/web/index.html', '')
        venue = page_response('http://202.117.17.144:8080/web/product/show.html?id=103',
                              '<input id="userno" value="test-user">')
        session = Mock()
        session.get.side_effect = [page, home, page, page, home, venue]
        report = {}
        with patch('campus_login.time.monotonic', side_effect=lambda: self.elapsed):
            identity = login_with_retry(session, 'user', 'password', '103', retry_not_ready=True,
                                        retry_interval=2, report=report, sleeper=self.sleep,
                                        clock=lambda: self.elapsed)
        self.assertEqual(identity, 'test-user')
        self.assertEqual(report['attempts'], 2)
        self.assertEqual(self.sleeps, [2])
        session.post.assert_not_called()

    @patch('campus_login.login')
    def test_explicit_account_restriction_does_not_retry(self, login):
        page = page_response('http://202.117.17.144:8080/errorpage.html', '限制预约')
        login.side_effect = VenueRestricted(page)
        report = {}
        with self.assertRaises(VenueRestricted):
            self.invoke(retry_not_ready=True, max_attempts=180, report=report)
        self.assertEqual(login.call_count, 1)
        self.assertEqual(report['error']['reason'], 'venue_restricted')


if __name__ == '__main__':
    unittest.main()
