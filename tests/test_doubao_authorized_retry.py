import hashlib
import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from liveclip.doubao_audio import review_cached
from liveclip.model import Client


class AuthorizedRetryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cache = self.root / 'cache'
        self.key = patch.dict('os.environ', {'ARK_API_KEY': 'test-only-key'})
        self.key.start()
        self.addCleanup(self.key.stop)

    def response(self):
        return io.BytesIO(json.dumps({'id': 'retry-response', 'status': 'completed',
            'model': Client('doubao').model, 'output': [{'content': [
                {'type': 'output_text', 'text': '{"ok":true}'}]}]}).encode())

    def fail_once(self, status=429):
        body = io.BytesIO(json.dumps({'error': {'code': 'ModelAccountTpmRateLimitExceeded',
            'message': 'rate limit test-only-key'}}).encode())
        error = urllib.error.HTTPError('https://ark.example', status, 'limited',
            {'x-request-id': 'failed-request', 'Retry-After': '60'}, body)
        with patch('urllib.request.urlopen', side_effect=error) as send:
            with self.assertRaises(RuntimeError):
                review_cached(Client('doubao'), 'same prompt', None, self.cache)
            self.assertEqual(send.call_count, 1)
        return next(self.cache.glob('*.json'))

    def authorize(self, receipt):
        old = json.loads(receipt.read_text())
        auth = self.root / 'authorization.json'
        auth.write_text(json.dumps({'request_key': old['request_key'],
            'model': old['model'], 'failed_receipt_sha256': hashlib.sha256(receipt.read_bytes()).hexdigest(),
            'authorized_by': 'explicit user retry instruction', 'authorized_at': '2026-12-01T04:00:00Z',
            'max_retries': 1, 'status': 'pending'}))
        return auth

    def test_http_error_details_retained_without_secret(self):
        path = self.fail_once()
        saved = json.loads(path.read_text())
        self.assertEqual(saved['error_code'], 'ModelAccountTpmRateLimitExceeded')
        self.assertEqual(saved['request_id'], 'failed-request')
        self.assertEqual(saved['retry_after'], '60')
        self.assertNotIn('test-only-key', path.read_text())

    def test_only_authorized_429_retries_and_keeps_prior_receipt(self):
        path = self.fail_once()
        old = json.loads(path.read_text())
        auth = self.authorize(path)
        with patch('urllib.request.urlopen', return_value=self.response()) as send:
            self.assertEqual(review_cached(Client('doubao'), 'same prompt', None, self.cache,
                retry_authorization=auth), {'ok': True})
            self.assertEqual(review_cached(Client('doubao'), 'same prompt', None, self.cache,
                retry_authorization=auth), {'ok': True})
            self.assertEqual(send.call_count, 1)
        saved = json.loads(path.read_text())
        self.assertEqual(saved['previous_attempts'], [old])
        self.assertEqual(json.loads(auth.read_text())['status'], 'consumed')

    def test_second_failure_does_not_automatically_submit_again(self):
        path = self.fail_once()
        auth = self.authorize(path)
        error = urllib.error.HTTPError('https://ark.example', 429, 'limited', {}, io.BytesIO(b'{}'))
        with patch('urllib.request.urlopen', side_effect=error) as send:
            for _ in range(2):
                with self.assertRaises(RuntimeError):
                    review_cached(Client('doubao'), 'same prompt', None, self.cache,
                        retry_authorization=auth)
            self.assertEqual(send.call_count, 1)

    def test_changed_receipt_and_non_429_still_block(self):
        for status in (429, 500):
            with self.subTest(status=status):
                self.cache = self.root / str(status)
                path = self.fail_once(status)
                auth = self.authorize(path)
                if status == 429:
                    path.write_text(path.read_text() + ' ')
                with patch('urllib.request.urlopen') as send:
                    with self.assertRaises(RuntimeError):
                        review_cached(Client('doubao'), 'same prompt', None, self.cache,
                            retry_authorization=auth)
                    send.assert_not_called()

    def test_request_slot_waits_after_previous_completion(self):
        from liveclip.doubao_audio import request_slot
        now = [100.0]
        sleeps = []
        def sleep(seconds):
            sleeps.append(seconds)
            now[0] += seconds
        with request_slot(60, root=self.root / 'pacing', clock=lambda: now[0], sleep=sleep):
            now[0] += 5
        with request_slot(60, root=self.root / 'pacing', clock=lambda: now[0], sleep=sleep):
            self.assertGreaterEqual(now[0], 165)
        self.assertEqual(sum(sleeps), 60)

    def test_unknown_outcome_cannot_use_http_429_authorization(self):
        with patch('urllib.request.urlopen', side_effect=TimeoutError()):
            with self.assertRaises(RuntimeError):
                review_cached(Client('doubao'), 'same prompt', None, self.cache)
        path = next(self.cache.glob('*.json'))
        auth = self.authorize(path)
        with patch('urllib.request.urlopen') as send:
            with self.assertRaises(RuntimeError):
                review_cached(Client('doubao'), 'same prompt', None, self.cache,
                    retry_authorization=auth)
            send.assert_not_called()

    def test_completed_cache_does_not_wait_or_send(self):
        with patch('urllib.request.urlopen', return_value=self.response()):
            review_cached(Client('doubao'), 'same prompt', None, self.cache)
        with patch('liveclip.doubao_audio.request_slot', side_effect=AssertionError('must not wait')), \
                patch('urllib.request.urlopen') as send:
            self.assertEqual(review_cached(Client('doubao'), 'same prompt', None, self.cache,
                min_interval_seconds=60), {'ok': True})
            send.assert_not_called()


if __name__ == '__main__':
    unittest.main()
