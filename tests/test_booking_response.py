import unittest
from unittest.mock import Mock, mock_open, patch

from PlayBadminton import YiDongJiaoDa


class BookingResponseTests(unittest.TestCase):
    def setUp(self):
        with patch('PlayBadminton.load_session', return_value=False):
            self.client = YiDongJiaoDa('test-user', 'test-password', '103')
        self.client.session = Mock()
        self.client.session.get.return_value.json.return_value = {
            'id': 'challenge', 'captcha': {
                'backgroundImage': 'data:image/jpeg;base64,YWJj',
                'sliderImage': 'data:image/png;base64,YWJj',
                'backgroundImageWidth': 260, 'backgroundImageHeight': 159,
                'sliderImageWidth': 30, 'sliderImageHeight': 159}}
        self.client.session.post.return_value.status_code = 200
        self.court = ['court', 'Court 1', '1', '20:01-21:00', 'stock', '2026-11-25']

    def book(self, payload):
        self.client.session.post.return_value.json.return_value = payload
        with patch('builtins.open', mock_open()), patch('PlayBadminton.build_post', return_value={}):
            return self.client.book(False, self.court, [])

    def test_explicit_failure_returns_zero_instead_of_str_shadowing_crash(self):
        self.assertEqual(self.book({'result': 0, 'message': '场地已被预约'}), (0, 'null', 'null'))
        self.assertEqual(self.client.last_booking_response['result'], '0')
        self.client.session.post.assert_called_once()

    def test_success_supports_both_known_order_shapes(self):
        for obj in ({'orderid': 'order'}, {'order': {'orderid': 'order'}}):
            with self.subTest(obj=obj):
                self.assertEqual(self.book({'result': 1, 'message': '未支付', 'object': obj}), (1, 'order', '20'))

    def test_unclear_response_still_stops_for_order_reconciliation(self):
        with self.assertRaises(RuntimeError):
            self.book({'result': 1, 'message': 'unknown', 'object': {}})

    def test_recorded_business_message_redacts_credentials(self):
        self.book({'result': '0', 'message': 'test-user test-password'})
        self.assertNotIn('test-user', self.client.last_booking_response['message'])
        self.assertNotIn('test-password', self.client.last_booking_response['message'])


if __name__ == '__main__':
    unittest.main()
