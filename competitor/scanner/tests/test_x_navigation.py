import unittest
from types import SimpleNamespace
from playwright.sync_api import Error, TimeoutError
from competitor_brief.collectors.social.x import navigate_account


class Page:
    def __init__(self, status=200, error=None, url='https://x.com/OpenAI'):
        self.status, self.error, self.url = status, error, url
        self.listener = None

    def on(self, event, callback):
        self.listener = callback

    def remove_listener(self, event, callback):
        assert self.listener == callback
        self.listener = None

    def goto(self, *args, **kwargs):
        response = SimpleNamespace(status=self.status, url=self.url,
                                   request=SimpleNamespace(resource_type='document'))
        if self.status is not None:
            self.listener(response)
        if self.error:
            raise self.error
        return response


class NavigationTests(unittest.TestCase):
    def test_http_error_is_retained_and_listener_removed(self):
        page = Page(403, Error('net::ERR_HTTP_RESPONSE_CODE_FAILURE'))
        with self.assertRaisesRegex(RuntimeError, 'HTTP 403'):
            navigate_account(page, 'OpenAI')
        self.assertIsNone(page.listener)

    def test_no_response_and_login_have_distinct_diagnostics(self):
        for page, expected in [(Page(None, Error('net::ERR_CONNECTION_RESET')), '未收到文档响应'),
                               (Page(url='https://x.com/i/flow/login'), '需要登录')]:
            with self.assertRaisesRegex(RuntimeError, expected):
                navigate_account(page, 'OpenAI')
            self.assertIsNone(page.listener)

    def test_success_and_navigation_timeout_continue_to_content_check(self):
        for page in [Page(), Page(error=TimeoutError('navigation timed out'))]:
            navigate_account(page, 'OpenAI')
            self.assertIsNone(page.listener)
