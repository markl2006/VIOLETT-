"""Exercise the monitor against ephemeral loopback sockets and mock recovery."""

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch

import prime_uptime as uptime


HEALTHY = uptime.Probe('healthy', 'connected', 'healthy')
REFUSED = uptime.Probe('unreachable', 'refused', 'connection_refused')
TIMEOUT = uptime.Probe('unhealthy', 'connected', 'health_timeout')


@contextmanager
def loopback_http(status=200, body=b'', content_type='application/json', location=None):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            requests.append(self.path)
            try:
                self.send_response(status)
                self.send_header('Content-Type', content_type)
                self.send_header('Content-Length', str(len(body)))
                if location:
                    self.send_header('Location', location)
                self.end_headers()
                self.wfile.write(body)
            except ConnectionError:
                pass

    with HTTPServer((uptime.HOST, 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01})
        worker.start()
        try:
            with patch.object(uptime, 'PORT', server.server_port):
                yield requests
        finally:
            server.shutdown()
            worker.join()


class UptimeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.status_file = self.root / 'status.json'

    def status(self):
        return json.loads(self.status_file.read_text(encoding='utf-8'))

    def recovery(self):
        exe = self.root / 'stage-test.exe'
        exe.write_bytes(b'fake EXE for hashing only')
        code = self.root / 'server.py'
        code.write_text('# dummy file, never executed\n', encoding='utf-8')
        data = {'argv': [str(exe), str(code)], 'cwd': str(self.root),
                'required_files': {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in (exe, code)},
                'refused_polls': 2, 'cooldown_seconds': 60}
        config = self.root / 'recovery.json'
        config.write_text(json.dumps(data), encoding='utf-8')
        return uptime.Recovery.load(config), code, config

    def test_health_request_and_status_discard_sensitive_body(self):
        payload = b'{"status":"online","agent":"VIOLETT","vault":{"path":"PRIVATE_VAULT_MARKER"}}'
        with loopback_http(body=payload) as requests, patch.object(uptime.Recovery, 'launch') as launch:
            self.assertEqual(uptime.main(['--status-file', str(self.status_file), '--once']), 0)
            self.assertEqual(requests, ['/health'])
            launch.assert_not_called()
        self.assertEqual(self.status()['state'], 'healthy')
        self.assertEqual(self.status()['mode'], 'monitor_only')
        self.assertEqual(self.status()['listener'], 'connected')
        self.assertNotIn('PRIVATE_VAULT_MARKER', self.status_file.read_text(encoding='utf-8'))
        self.assertFalse(list(self.root.glob('*.tmp')))

    def test_https_redirect_is_not_followed(self):
        with loopback_http(status=302, location='https://invalid.example.test/vault') as requests:
            self.assertEqual(uptime.poll_health(1), uptime.Probe('unhealthy', 'connected', 'unexpected_http'))
        self.assertEqual(requests, ['/health'])

    def test_invalid_health_still_counts_listener_as_occupied(self):
        bodies = (b'broken JSON', b'{"status":"online","agent":"OTHER"}', b'a' * (uptime.MAX_HEALTH_BYTES + 1))
        for body in bodies:
            with self.subTest(body_length=len(body)), loopback_http(body=body):
                self.assertEqual(uptime.poll_health(1), uptime.Probe('unhealthy', 'connected', 'invalid_health'))
                self.assertFalse(uptime.port_available(1))

    def test_refused_port_allows_exclusive_probe(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as port_socket:
            port_socket.bind((uptime.HOST, 0))
            port = port_socket.getsockname()[1]
            with patch.object(uptime, 'PORT', port), \
                    patch.object(uptime.socket, 'create_connection', side_effect=ConnectionRefusedError):
                self.assertFalse(uptime.port_available(1))
        with patch.object(uptime, 'PORT', port):
            # Windows can take about two seconds to return a refused connection.
            self.assertEqual(uptime.poll_health(4), REFUSED)
            self.assertTrue(uptime.port_available(4))

    def test_connect_timeout_does_not_count_as_refusal(self):
        with patch.object(uptime.http.client.HTTPConnection, 'connect', side_effect=TimeoutError):
            self.assertEqual(uptime.poll_health(1), uptime.Probe('unreachable', 'unknown', 'connect_error'))

    def test_open_socket_timeout_keeps_listener_occupied(self):
        with loopback_http(), patch.object(uptime.http.client.HTTPConnection, 'getresponse', side_effect=TimeoutError):
            self.assertEqual(uptime.poll_health(1), TIMEOUT)

    def test_single_instance_blocks_a_second_lock_and_releases_on_close(self):
        with uptime.single_instance(self.status_file):
            with self.assertRaises(uptime.AlreadyRunning), uptime.single_instance(self.status_file):
                self.fail('second instance accessed the same status file')
        with uptime.single_instance(self.status_file):
            pass

    def test_monitor_only_cannot_launch_after_repeated_refusals(self):
        monitor = uptime.Monitor(self.status_file, 1)
        with patch.object(uptime, 'poll_health', return_value=REFUSED), patch.object(uptime, 'port_available') as check_port:
            for _ in range(5):
                monitor.tick()
        check_port.assert_not_called()
        self.assertEqual(self.status()['consecutive_refusals'], 5)
        self.assertIsNone(self.status()['last_recovery_result'])

    def test_monitor_only_releases_wake_request_when_prime_is_offline(self):
        monitor = uptime.Monitor(self.status_file, 1, keep_awake=True)
        healthy = uptime.Probe('healthy', 'connected', 'healthy')
        with patch.object(uptime, 'poll_health', side_effect=[healthy, REFUSED]), \
                patch.object(uptime, 'update_wake_request', side_effect=['active', 'released']) as update:
            monitor.tick()
            self.assertEqual(self.status()['wake_request'], 'active')
            monitor.tick()
            self.assertEqual(self.status()['wake_request'], 'released')
        self.assertEqual([call.args for call in update.call_args_list], [(True,), (False,)])

    def test_recovery_requires_consecutive_refusals(self):
        config, _, _ = self.recovery()
        monitor = uptime.Monitor(self.status_file, 1, config)
        with patch.object(uptime, 'poll_health', side_effect=[REFUSED, TIMEOUT, REFUSED]), \
                patch.object(uptime.Recovery, 'launch') as launch:
            for _ in range(3):
                monitor.tick()
        launch.assert_not_called()
        self.assertEqual(self.status()['consecutive_refusals'], 1)

    def test_recovery_spawns_once_and_restart_respects_persisted_cooldown(self):
        config, _, _ = self.recovery()
        monitor = uptime.Monitor(self.status_file, 1, config)

        def assert_persisted_before_launch():
            self.assertEqual(self.status()['last_recovery_result'], 'requested')

        with patch.object(uptime, 'poll_health', return_value=REFUSED), \
                patch.object(uptime, 'port_available', return_value=True) as guard, \
                patch.object(uptime.Recovery, 'launch', side_effect=assert_persisted_before_launch) as launch:
            monitor.tick()
            launch.assert_not_called()
            monitor.tick()
            launch.assert_called_once_with()
            self.assertEqual(guard.call_count, 2)
            self.assertEqual(self.status()['last_recovery_result'], 'launched')
            timestamp = datetime.fromisoformat(self.status()['last_recovery_attempt_at'])
            self.assertEqual(timestamp.tzinfo, timezone.utc)
            restarted = uptime.Monitor(self.status_file, 1, config)
            for _ in range(4):
                restarted.tick()
            launch.assert_called_once_with()

    def test_last_availability_recheck_blocks_a_new_listener(self):
        config, _, _ = self.recovery()
        monitor = uptime.Monitor(self.status_file, 1, config)
        with patch.object(uptime, 'poll_health', return_value=REFUSED), \
                patch.object(uptime, 'port_available', side_effect=[True, False]), \
                patch.object(uptime.Recovery, 'launch') as launch:
            monitor.tick()
            monitor.tick()
        launch.assert_not_called()
        self.assertEqual(self.status()['last_recovery_result'], 'port_unavailable')
        self.assertEqual(self.status()['consecutive_refusals'], 0)

    def test_fingerprint_mismatch_blocks_launch(self):
        config, code, _ = self.recovery()
        code.write_text('# changed', encoding='utf-8')
        monitor = uptime.Monitor(self.status_file, 1, config)
        with patch.object(uptime, 'poll_health', return_value=REFUSED), \
                patch.object(uptime.Recovery, 'launch') as launch:
            monitor.tick()
            monitor.tick()
        launch.assert_not_called()
        self.assertEqual(self.status()['last_recovery_result'], 'verification_failed')

    def test_failed_status_write_prevents_launch(self):
        config, _, _ = self.recovery()
        monitor = uptime.Monitor(self.status_file, 1, config)
        with patch.object(uptime, 'poll_health', return_value=REFUSED), \
                patch.object(uptime, 'port_available', return_value=True), \
                patch.object(uptime.Recovery, 'launch') as launch:
            monitor.tick()
            with patch.object(uptime, 'write_status', side_effect=PermissionError), self.assertRaises(PermissionError):
                monitor.tick()
        launch.assert_not_called()

    def test_recovery_config_requires_executable_fingerprint(self):
        config, _, config_path = self.recovery()
        data = json.loads(config_path.read_text(encoding='utf-8'))
        del data['required_files'][config.argv[0]]
        config_path.write_text(json.dumps(data), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'executable must be fingerprinted'):
            uptime.Recovery.load(config_path)

    def test_launch_uses_pinned_absolute_executable_and_no_shell(self):
        config, _, _ = self.recovery()
        with patch.object(uptime.subprocess, 'Popen') as launch:
            config.launch()
        args, kwargs = launch.call_args
        self.assertEqual(args, (config.argv,))
        self.assertEqual(kwargs['cwd'], config.cwd)
        self.assertEqual(kwargs['executable'], config.argv[0])
        self.assertFalse(kwargs['shell'])


if __name__ == '__main__':
    unittest.main()
