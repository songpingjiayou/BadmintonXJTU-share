import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

import requests
from session_store import load_session


class SessionStoreTests(unittest.TestCase):
    @patch('session_store._crypt', side_effect=OSError('cannot decrypt'))
    def test_unreadable_cache_does_not_prevent_fresh_login(self, _):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'session.bin'
            path.write_bytes(b'encrypted-cache')
            session = requests.Session()
            self.assertFalse(load_session(session, 'test-user', path))
            self.assertEqual(len(session.cookies), 0)
            self.assertEqual(path.read_bytes(), b'encrypted-cache')


if __name__ == '__main__':
    unittest.main()
