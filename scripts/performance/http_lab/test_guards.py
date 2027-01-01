"""Local safety-contract tests; no sockets, credentials or database connections."""
import io
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import lab_wsgi


class FixtureGuardTests(unittest.TestCase):
    def setUp(self):
        self.nonce = 'synthetic-nonce-for-unit-tests-only'
        self.env = {'TT_LAB_NONCE': self.nonce, 'TT_LAB_INSTANCE': 'perf-lab-unit',
                    'TT_LAB_PATHS': json.dumps(['/api/assets/'])}
        self.forwarded = []
        def django_app(environ, start_response):
            self.forwarded.append(environ.copy())
            start_response('200 OK', [])
            return [b'{}']
        with patch.dict(os.environ, self.env, clear=True), patch.object(lab_wsgi, 'configure'), patch.object(
                lab_wsgi, 'get_wsgi_application', return_value=django_app):
            self.app = lab_wsgi.build_application()

    def call(self, **overrides):
        environ = {'REMOTE_ADDR': '127.0.0.1', 'HTTP_X_TT_PERF_NONCE': self.nonce,
                   'REQUEST_METHOD': 'GET', 'PATH_INFO': '/api/assets/', 'wsgi.url_scheme': 'http'}
        environ.update(overrides)
        status = []
        result = json.loads(b''.join(self.app(environ, lambda s, h: status.append(s))))
        return status[0].split()[0], result

    def test_reject_other_hosts_methods_and_paths(self):
        for changes, expected in [({'REMOTE_ADDR': '10.1.0.4'}, '403'), ({'HTTP_X_TT_PERF_NONCE': 'wrong'}, '403'),
                                  ({'REQUEST_METHOD': 'POST'}, '405'), ({'PATH_INFO': '/admin/'}, '404')]:
            with self.subTest(changes=changes):
                self.assertEqual(self.call(**changes)[0], expected)
        self.assertEqual(self.forwarded, [])

    def test_nonce_handshake_never_calls_django(self):
        with patch.dict(os.environ, self.env, clear=True):
            status, result = self.call(PATH_INFO='/__tt_perf_fixture__')
        self.assertEqual(status, '200')
        self.assertEqual(result, {'nonce': self.nonce, 'instance': 'perf-lab-unit'})
        self.assertFalse(self.forwarded)

    def test_only_approved_get_simulates_https(self):
        status, result = self.call(HTTP_X_FORWARDED_PROTO='untrusted')
        self.assertEqual(status, '200')
        self.assertEqual(len(self.forwarded), 1)
        self.assertEqual(self.forwarded[0]['wsgi.url_scheme'], 'https')
        self.assertNotIn('HTTP_X_FORWARDED_PROTO', self.forwarded[0])

    def test_wrong_database_rejected_without_connection(self):
        from unittest.mock import Mock
        connection = Mock(vendor='sqlite')
        connection.settings_dict = {'NAME': 'real_database'}
        with patch.dict(os.environ, {'TT_LAB_ROOT': '/tmp/tt-pg-http-synthetic'}, clear=True):
            with self.assertRaisesRegex(RuntimeError, 'non-lab database'):
                lab_wsgi.verify_database(None, connection)
        connection.cursor.assert_not_called()


if __name__ == '__main__':
    unittest.main()
