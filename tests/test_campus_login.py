import base64
import unittest
from unittest.mock import Mock
import requests

from Crypto.Cipher import PKCS1_v1_5
from Crypto.PublicKey import RSA

from campus_login import CAS, MFARequired, LoginError, VenueNotReady, VenueRestricted, login, venue_identity


def page_response(url, text):
    response = requests.Response()
    response.status_code = 200
    response.url = url
    response._content = text.encode('utf-8')
    response.encoding = 'utf-8'
    response.request = requests.Request('GET', url).prepare()
    return response


class CampusLoginTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = RSA.generate(1024)

    def setUp(self):
        self.session = Mock()
        self.page = Mock(url=CAS + '/login?service=example', text=(
            '<form id="fm1"><input name="execution" value="execution-state">'
            '<input name="_eventId" value="submit"></form>'))
        key = Mock(text=self.key.public_key().export_key().decode())
        venue = Mock(text='<input id="userno" value="test-user">')
        self.empty_venue = Mock(text='<input id="userno" value="">')
        self.session.get.side_effect = [self.empty_venue, self.page, key, venue]
        self.detect = Mock()
        self.detect.json.return_value = {'code': 0, 'data': {'state': 'mfa-state', 'need': False}}
        self.session.post.side_effect = [self.detect, Mock()]

    def test_password_is_encrypted_and_session_is_verified(self):
        self.assertEqual(login(self.session, 'test-user', 'test-password', '103'), 'test-user')
        submitted = self.session.post.call_args_list[1].kwargs['data']
        self.assertTrue(submitted['password'].startswith('__RSA__'))
        decrypted = PKCS1_v1_5.new(self.key).decrypt(base64.b64decode(submitted['password'][7:]), b'')
        self.assertEqual(decrypted, b'test-password')
        self.assertEqual(submitted['mfaState'], 'mfa-state')
        self.assertEqual(self.session.post.call_args_list[1].args[0], self.page.url)

    def test_required_mfa_stops_before_submitting_login(self):
        self.detect.json.return_value['data']['need'] = True
        with self.assertRaises(MFARequired):
            login(self.session, 'test-user', 'test-password', '103')
        self.assertEqual(self.session.post.call_count, 1)

    def test_empty_venue_identity_is_not_login_success(self):
        key = Mock(text=self.key.public_key().export_key().decode())
        venue = Mock(text='<input id="userno" value="">')
        self.session.get.side_effect = [self.empty_venue, self.page, key, venue]
        with self.assertRaises(LoginError):
            login(self.session, 'test-user', 'test-password', '103')

    def test_valid_cached_session_skips_cas_and_password(self):
        self.session.get.side_effect = [Mock(text='<input id="userno" value="test-user">')]
        self.assertEqual(login(self.session, 'test-user', 'test-password', '103'), 'test-user')
        self.session.post.assert_not_called()
        self.assertEqual(self.session.get.call_count, 1)

    def test_error_page_200_is_not_authenticated_even_with_userno(self):
        page = page_response('http://202.117.17.144:8080/errorpage.html',
                             '<input id="userno" value="test-user"><p>暂时不可用</p>')
        with self.assertRaises(VenueNotReady):
            venue_identity(page)

    def test_explicit_restriction_is_not_treated_as_temporary(self):
        page = page_response('http://202.117.17.144:8080/errorpage.html', '<p>账号被限制预约</p>')
        with self.assertRaises(VenueRestricted):
            venue_identity(page)

    def test_cas_form_return_after_submission_requires_human_check(self):
        self.session.post.side_effect = [self.detect, self.page]
        with self.assertRaises(LoginError) as caught:
            login(self.session, 'test-user', 'test-password', '103')
        self.assertNotIsInstance(caught.exception, VenueNotReady)
        self.assertEqual(self.session.get.call_count, 3)


if __name__ == '__main__':
    unittest.main()
