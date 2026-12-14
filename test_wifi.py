import contextlib
import io
import json
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from unittest.mock import patch

import wifi_analyze as ai
import wifi_status as status


class DiagnosticsTests(unittest.TestCase):
    def test_linux_partial_loss_and_macos_total_loss(self):
        sample = ('4 packets transmitted, 3 received, 25% packet loss\n'
                  'rtt min/avg/max/mdev = 1.0/5.2/9.8/4.1 ms')
        self.assertEqual(status.parse_unix_ping(sample), dict(sent=4, received=3, loss_pct=25,
                                                              min_ms=1, avg_ms=5.2, max_ms=9.8))
        self.assertEqual(status.parse_unix_ping('2 packets transmitted, 0 packets received'),
                         dict(sent=2, received=0, loss_pct=100))
        self.assertIsNone(status.parse_unix_ping('permission denied'))

    def test_gateway_selection(self):
        for env, flags, expected in [({}, [], '10.0.0.1'), ({'WIFI_ROUTER': '10.0.0.2'}, [], '10.0.0.2'),
                                     ({'WIFI_ROUTER': '10.0.0.2'}, ['--router', '10.0.0.3'], '10.0.0.3')]:
            out = io.StringIO()
            with self.subTest(expected), patch.dict(status.os.environ, env, clear=True), patch('sys.argv', ['wifi_status.py', *flags]), patch.object(status, 'radio_info', return_value=('wlan0', '10.0.0.1', {})), patch.object(status, 'ping', return_value={'received': 1}) as probe, contextlib.redirect_stdout(out):
                self.assertEqual(status.main(), 0)
                self.assertEqual(probe.call_args.args[1], expected)
                self.assertEqual(json.loads(out.getvalue())['router'], expected)

    def test_missing_evidence_and_non_numeric_fields(self):
        for report in [{'schema': 1, 'radio': {}, 'router_ping': None},
                       {'schema': 1, 'radio': {'channel': 'private name'}}]:
            with self.assertRaises(ValueError):
                ai.metrics(report)

    def test_cleartext_remote_endpoint_rejected(self):
        with self.assertRaisesRegex(ValueError, 'HTTPS'):
            ai.analyze('http://192.0.2.1/v1', 'model', 'private', {})

    def test_model_request_contains_only_measurements(self):
        captured = {}

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                captured.update(path=self.path, body=json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"choices":[{"message":{"content":"Repeat near the access point."}}]}')

            def log_message(self, *args):
                pass

        snapshot = {'schema': 1, 'router': '192.168.1.1', 'interface': 'private',
                    'radio': {'rssi_dbm': -72, 'ssid': 'private'}, 'router_ping': None}
        with HTTPServer(('127.0.0.1', 0), Handler) as server:
            server.timeout = 2
            worker = Thread(target=server.handle_request)
            worker.start()
            try:
                advice = ai.analyze(f'http://127.0.0.1:{server.server_port}/v1', 'model', None, ai.metrics(snapshot))
            finally:
                worker.join()
        self.assertEqual(advice, 'Repeat near the access point.')
        self.assertEqual(captured['path'], '/v1/chat/completions')
        self.assertEqual(json.loads(captured['body']['messages'][1]['content']), {'radio': {'rssi_dbm': -72}})


if __name__ == '__main__':
    unittest.main()
