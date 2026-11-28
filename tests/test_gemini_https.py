"""Real loopback TLS/HTTP and durable API policy, with disposable credentials.

Android's JNI runner selects STORE_PLATFORM='android' and a separate Keystore
alias. No test sends a request outside 127.0.0.1 or reads user key material.
"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from src import http_pool
from src.api_manager import APIKeyManager
from src.config import APIKeyEntry, Config
from src.config_store import ConfigStore
from src.exceptions import (APIHTTPError, APITransportError, APIPairUnavailableError,
                            AllKeysExhaustedError, RateLimitError, TranslationCancelledError)
from src.gemini_client import GeminiClient, extract_text, post_json_sync
from src.rate_limiter import RateLimiter

STORE_PLATFORM = 'linux'
CERTS = Path(__file__).parent / 'fixtures' / 'https'


def _generate_ephemeral_loopback_certs(target_dir: Path) -> Path:
    """Generate disposable 127.0.0.1 test CA + server certs when fixtures are absent (e.g. CI)."""
    openssl = shutil.which('openssl')
    if not openssl:
        raise FileNotFoundError('openssl is required to generate ephemeral loopback test certificates')
    ca_key = target_dir / 'ca.key'
    ca_pem = target_dir / 'ca.pem'
    server_key = target_dir / 'server.key'
    server_csr = target_dir / 'server.csr'
    server_pem = target_dir / 'server.pem'
    ext_cfg = target_dir / 'server_ext.cnf'
    ca_cfg = target_dir / 'ca.cnf'

    ca_cfg.write_text(
        '[req]\n'
        'distinguished_name = dn\n'
        'x509_extensions = v3_ca\n'
        'prompt = no\n'
        '[dn]\n'
        'CN = EMT Offline Test CA\n'
        '[v3_ca]\n'
        'basicConstraints = critical, CA:TRUE\n'
        'keyUsage = critical, keyCertSign, cRLSign\n'
        'subjectKeyIdentifier = hash\n'
        'authorityKeyIdentifier = keyid:always,issuer\n',
        encoding='utf-8',
    )
    ext_cfg.write_text(
        'basicConstraints = critical, CA:FALSE\n'
        'keyUsage = critical, digitalSignature, keyEncipherment\n'
        'extendedKeyUsage = serverAuth\n'
        'subjectKeyIdentifier = hash\n'
        'authorityKeyIdentifier = keyid,issuer\n'
        'subjectAltName = IP:127.0.0.1\n',
        encoding='utf-8',
    )
    subprocess.run(
        [openssl, 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
         '-keyout', str(ca_key), '-out', str(ca_pem),
         '-days', '2', '-config', str(ca_cfg)],
        check=True, capture_output=True, text=True, timeout=30,
    )
    subprocess.run(
        [openssl, 'req', '-newkey', 'rsa:2048', '-nodes',
         '-keyout', str(server_key), '-out', str(server_csr),
         '-subj', '/CN=127.0.0.1'],
        check=True, capture_output=True, text=True, timeout=30,
    )
    subprocess.run(
        [openssl, 'x509', '-req', '-in', str(server_csr),
         '-CA', str(ca_pem), '-CAkey', str(ca_key), '-CAcreateserial',
         '-out', str(server_pem), '-days', '2', '-extfile', str(ext_cfg)],
        check=True, capture_output=True, text=True, timeout=30,
    )
    return target_dir


def answer():
    return {'candidates': [{'content': {'parts': [{'text': 'Türkçe fixture yanıtı'}]},
                            'finishReason': 'STOP'}], 'usageMetadata': {'totalTokenCount': 7}}


class GeminiHTTPSTests(unittest.TestCase):
    _ephemeral_cert_dir = None
    _certs_dir = CERTS

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        required = ('ca.pem', 'server.pem', 'server.key')
        if all((CERTS / name).is_file() for name in required):
            cls._certs_dir = CERTS
            cls._ephemeral_cert_dir = None
        else:
            cls._ephemeral_cert_dir = tempfile.TemporaryDirectory(prefix='emt-https-certs-')
            cls._certs_dir = _generate_ephemeral_loopback_certs(Path(cls._ephemeral_cert_dir.name))

    @classmethod
    def tearDownClass(cls):
        if cls._ephemeral_cert_dir is not None:
            cls._ephemeral_cert_dir.cleanup()
            cls._ephemeral_cert_dir = None
        super().tearDownClass()
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.actions, self.requests = [], []
        self.lock = threading.Lock()
        self.entered, self.release = threading.Event(), threading.Event()
        self.block = False
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                with owner.lock:
                    owner.requests.append({'key': self.headers.get('x-goog-api-key'),
                                           'path': self.path, 'payload': body})
                    action = owner.actions.pop(0) if owner.actions else {'status': 200, 'body': answer()}
                owner.entered.set()
                if owner.block:
                    owner.release.wait(5)
                if action.get('delay'):
                    time.sleep(action['delay'])
                raw = json.dumps(action.get('body', answer())).encode()
                try:
                    self.send_response(action['status'])
                    self.send_header('Content-Length', str(len(raw)))
                    for key, value in action.get('headers', {}).items():
                        self.send_header(key, value)
                    self.end_headers()
                    self.wfile.write(raw)
                except (OSError, ssl.SSLError):
                    pass

        try:
            self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        except PermissionError:
            self.skipTest('Loopback TLS requires permission to create local TCP sockets')
        # server_close() joins request handlers, including late timeout replies.
        self.server.daemon_threads = False
        server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server_context.load_cert_chain(self._certs_dir / 'server.pem', self._certs_dir / 'server.key')
        self.server.socket = server_context.wrap_socket(self.server.socket, server_side=True)
        # shutdown() waits for this poll; no need for the default 500 ms idle
        # delay in each fixture. Real TLS, request timeouts and races stay real.
        self.worker = threading.Thread(target=self.server.serve_forever,
                                       kwargs={'poll_interval': .01}, daemon=True)
        self.worker.start()
        self.url = f'https://127.0.0.1:{self.server.server_port}/generate'
        context = ssl.create_default_context(cafile=str(self._certs_dir / 'ca.pem'))
        self.trust = patch('src.http_pool.create_verified_context', return_value=context)
        self.trust.start()
        self.addCleanup(self.close_server)

    def close_server(self):
        self.release.set()
        self.trust.stop()
        with http_pool._POOL_LOCK:
            connections = http_pool._CONN_POOL.pop(('127.0.0.1', self.server.server_port), [])
        for connection in connections:
            connection.close()
        self.server.shutdown()
        self.server.server_close()
        self.worker.join(2)

    def config(self, keys=('fixture-A', 'fixture-B'), models=('first', 'second'), daily=30):
        config = Config()
        config.api_keys = [APIKeyEntry(k, list(models), daily_limit=daily) for k in keys]
        config.rate_limit.rpm = 120
        config.rate_limit.delay_between_requests = 0
        return config

    def manager(self, config=None, directory=None):
        return APIKeyManager.from_config(config or self.config(), directory=directory or self.root, log=Mock())

    def client(self, manager):
        def loopback_post(url, params, payload, timeout):
            if not params.get('key', '').startswith('fixture-'):
                raise AssertionError('Only fixture credentials are allowed')
            return post_json_sync(self.url, params, payload, timeout)
        return GeminiClient(manager, RateLimiter(120, 0), post=loopback_post)

    def generate(self, manager, **kwargs):
        key = kwargs.pop('key', None) or manager.get_next()
        return asyncio.run(self.client(manager).generate(key, {'fixture': True}, timeout=2, **kwargs))

    def counts(self, manager, requests, failed, unknown, tokens):
        stats = manager.get_stats()
        self.assertEqual(tuple(stats[k] for k in ('total_requests', 'failed_requests',
                                                  'unknown_usage_requests', 'total_tokens')),
                         (requests, failed, unknown, tokens))

    def test_http_statuses_cross_real_tls_and_persist_failure_accounting(self):
        for status in (400, 401, 403, 404, 408, 429, 500, 503):
            with self.subTest(status=status):
                directory = self.root / str(status)
                config = self.config()
                manager = self.manager(config, directory)
                self.actions.append({'status': status, 'body': {'error': {'message': 'fixture-private-body'}},
                                     'headers': {'Retry-After': '19'}})
                error = RateLimitError if status == 429 else APIHTTPError
                with self.assertRaises(error) as caught:
                    self.generate(manager)
                self.assertNotIn('fixture-private-body', str(caught.exception))
                self.assertNotIn('fixture-A', str(caught.exception))
                self.counts(self.manager(config, directory), 1, 1, 1, 0)
        self.assertEqual(len(self.requests), 8)
        self.assertTrue(all('key=' not in entry['path'] for entry in self.requests))

    def test_400_fallback_sends_exactly_two_posts_and_preserves_tokens(self):
        manager = self.manager()
        self.actions.extend([{'status': 400}, {'status': 200}])
        data = self.generate(manager, fallback_payload={'fallback': True})
        self.assertEqual(extract_text(data), 'Türkçe fixture yanıtı')
        self.assertEqual([r['payload'] for r in self.requests], [{'fixture': True}, {'fallback': True}])
        self.counts(self.manager(), 2, 1, 1, 7)

    def test_invalid_key_rotates_all_models_and_survives_new_manager(self):
        config = self.config()
        manager = self.manager(config)
        self.actions.append({'status': 400, 'body': {'error': {'details': [{'reason': 'API_KEY_INVALID'}]}}})
        with self.assertRaises(APIHTTPError):
            self.generate(manager)
        reopened = self.manager(config)
        self.assertEqual(reopened.get_next().key, 'fixture-B')
        self.generate(reopened)
        self.assertEqual([r['key'] for r in self.requests], ['fixture-A', 'fixture-B'])
        self.counts(reopened, 2, 1, 1, 7)
        raw = (self.root / '.api-budget.json').read_text()
        self.assertNotIn('fixture-A', raw)
        self.assertNotIn('first', raw)

    def test_permanent_pair_block_does_not_disable_the_other_model(self):
        config = self.config(keys=('fixture-A',))
        manager = self.manager(config)
        self.actions.append({'status': 404})
        with self.assertRaises(APIHTTPError):
            self.generate(manager)
        reopened = self.manager(config)
        self.assertEqual(reopened.get_next().model_name, 'second')
        self.generate(reopened)
        self.counts(reopened, 2, 1, 1, 7)

    def test_retry_after_survives_reopen_without_sleeping_or_new_post(self):
        config = self.config()
        manager = self.manager(config)
        self.actions.append({'status': 429, 'headers': {'Retry-After': '120'}})
        with self.assertRaises(RateLimitError):
            self.generate(manager)
        reopened = self.manager(config)
        _, wait, unavailable = reopened.budget.reserve('fixture-A', 'first', 30, 30)
        self.assertGreater(wait, 110)
        self.assertFalse(unavailable)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(reopened.get_next().key, 'fixture-B')

    def test_real_timeout_never_replays_post_and_keeps_unknown_usage(self):
        manager = self.manager()
        # Establish TLS first: a slow Android handshake must not turn this
        # response-read timeout scenario into a handshake timeout. No POST yet.
        connection = http_pool._acquire_conn('127.0.0.1', self.server.server_port, 2)
        connection.connect()
        http_pool._release_conn('127.0.0.1', self.server.server_port, connection)
        self.actions.append({'status': 200, 'delay': .6})
        with self.assertRaises(APITransportError) as caught:
            asyncio.run(self.client(manager).generate(manager.get_next(), {}, timeout=.15))
        self.assertTrue(caught.exception.timed_out)
        self.assertTrue(self.entered.wait(1))
        self.assertEqual(len(self.requests), 1)
        self.counts(self.manager(), 1, 1, 1, 0)

    def test_untrusted_certificate_is_rejected_before_http_request(self):
        manager = self.manager()
        with patch('src.http_pool.create_verified_context', return_value=ssl.create_default_context()):
            with self.assertRaises(APITransportError):
                self.generate(manager)
        self.assertEqual(self.requests, [])
        self.counts(self.manager(), 1, 1, 1, 0)

    def test_key_and_model_save_during_real_request_preserves_old_snapshot(self):
        store = ConfigStore((self.root,) * 5, platform_name=STORE_PLATFORM)
        self.assertTrue(store.save_user_models(['first', 'second']))
        self.assertTrue(store.save_user_api_key('fixture-A'))
        self.assertTrue(store.save_user_rpm(120))
        old = self.manager(store.get_config())
        self.block = True
        with ThreadPoolExecutor(max_workers=1) as executor:
            request = executor.submit(self.generate, old)
            try:
                self.assertTrue(self.entered.wait(2))
                self.assertTrue(store.save_user_models(['new-model']))
                self.assertTrue(store.save_user_api_key('fixture-B'))
                self.assertEqual((old.get_next().key, old.get_next().model_name), ('fixture-A', 'first'))
            finally:
                self.release.set()
            self.assertEqual(extract_text(request.result(5)), 'Türkçe fixture yanıtı')
        current = self.manager(store.get_config(reload=True))
        self.assertEqual((current.get_next().key, current.get_next().model_name), ('fixture-B', 'new-model'))
        self.generate(current)
        self.assertEqual([r['key'] for r in self.requests], ['fixture-A', 'fixture-B'])
        self.assertFalse((self.root / '.settings-transaction.json').exists())

    def test_two_managers_share_daily_ceiling_before_real_post(self):
        config = self.config(keys=('fixture-A',), models=('first',), daily=3)
        managers = [self.manager(deepcopy(config)) for _ in range(2)]
        barrier = threading.Barrier(2)
        def work(manager):
            barrier.wait(2)
            total = 0
            for _ in range(3):
                try:
                    self.generate(manager)
                    total += 1
                except (AllKeysExhaustedError, APIPairUnavailableError):
                    break
            return total
        with ThreadPoolExecutor(max_workers=2) as workers:
            accepted = list(workers.map(work, managers))
        self.assertEqual(sum(accepted), 3)
        self.assertEqual(len(self.requests), 3)
        self.counts(self.manager(config), 3, 0, 0, 21)

    def test_cancel_during_request_counts_response_without_publishing_it(self):
        manager = self.manager()
        cancel = threading.Event()
        self.block = True
        with ThreadPoolExecutor(max_workers=1) as executor:
            request = executor.submit(self.generate, manager, cancel_event=cancel)
            try:
                self.assertTrue(self.entered.wait(2))
                cancel.set()
            finally:
                self.release.set()
            with self.assertRaises(TranslationCancelledError):
                request.result(5)
        self.assertEqual(len(self.requests), 1)
        self.counts(self.manager(), 1, 0, 0, 7)
