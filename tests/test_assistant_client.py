"""Fallos transitorios, límite de reintentos y contrato real sin consumir la API."""

import json
import unittest
from unittest.mock import Mock, patch

import requests
from pydantic import SecretStr

from no2_madrid.api.config import Settings
from no2_madrid.api.services.assistant_client import GeminiClient, MockClient, ProviderUnavailable


class AssistantClientTests(unittest.TestCase):
    def setUp(self):
        self.client = GeminiClient(Settings(_env_file=None, google_api_key=SecretStr("test-secret")))
        self.narrative = MockClient().generate({})
        self.success = Mock(status_code=200)
        self.success.json.return_value = {"candidates": [{"finishReason": "STOP", "content": {
            "parts": [{"text": self.narrative.model_dump_json()}]}}]}

    @patch("no2_madrid.api.services.assistant_client.sleep")
    @patch("no2_madrid.api.services.assistant_client.requests.post")
    def test_transient_statuses_retry_with_backoff(self, post, sleep):
        for status in (429, 500, 502, 503, 504):
            with self.subTest(status=status):
                post.reset_mock()
                sleep.reset_mock()
                post.side_effect = [Mock(status_code=status, headers={}),
                                    Mock(status_code=status, headers={}), self.success]
                self.assertEqual(self.client.generate({}), self.narrative)
                self.assertEqual(post.call_count, 3)
                self.assertEqual([call.args[0] for call in sleep.call_args_list], [1., 2.])

    @patch("no2_madrid.api.services.assistant_client.sleep")
    @patch("no2_madrid.api.services.assistant_client.requests.post")
    def test_retry_limit_and_retry_after(self, post, sleep):
        post.return_value = Mock(status_code=429, headers={"Retry-After": "3"})
        with self.assertRaises(ProviderUnavailable):
            self.client.generate({})
        self.assertEqual(post.call_count, 3)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [3., 3.])
        post.reset_mock()
        sleep.reset_mock()
        post.return_value = Mock(status_code=429, headers={"Retry-After": "60"})
        with self.assertRaises(ProviderUnavailable):
            self.client.generate({})
        self.assertEqual(post.call_count, 1)
        sleep.assert_not_called()

    @patch("no2_madrid.api.services.assistant_client.requests.post")
    def test_permanent_error_timeout_and_invalid_json_are_not_retried(self, post):
        invalid = Mock(status_code=200)
        invalid.json.return_value = {"candidates": [{"finishReason": "STOP", "content": {
            "parts": [{"text": json.dumps({"summary": "incomplete"})}]}}]}
        for result in (Mock(status_code=403), requests.Timeout("private details"), invalid):
            with self.subTest(result=type(result).__name__):
                post.reset_mock()
                post.side_effect = [result]
                with self.assertRaises(ProviderUnavailable) as error:
                    self.client.generate({})
                self.assertNotIn("private details", str(error.exception))
                self.assertEqual(post.call_count, 1)

    @patch("no2_madrid.api.services.assistant_client.requests.post")
    def test_retries_can_be_disabled(self, post):
        self.client.retries = 0
        post.return_value = Mock(status_code=503)
        with self.assertRaises(ProviderUnavailable):
            self.client.generate({})
        self.assertEqual(post.call_count, 1)
