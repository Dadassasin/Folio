# Автоматизированные проверки авторизации.
"""Проверки начального отображения входа и фактического контракта сессии."""
from html.parser import HTMLParser
from test_platform import system
from api_autodoc.service import dispatch


class Elements(HTMLParser):
    def __init__(self, markup):
        super().__init__()
        self.elements = {}
        self.header = None
        self.feed(markup)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'header':
            self.header = attrs
        if 'id' in attrs:
            self.elements[attrs['id']] = attrs


def test_workspace_shell_hidden_until_verified(system):
    for path in ('/login', '/', '/connect', '/projects/tasks-demo/logs'):
        html = dispatch('GET', path, deps=system)['body']
        doc = Elements(html)
        assert 'hidden' in doc.header
        assert 'hidden' in doc.elements['application']
        assert 'hidden' not in doc.elements['login']
        assert 'hidden' in doc.elements['loginForm']
        assert doc.elements['adminToken']['type'] == 'password'
        assert doc.elements['showPassword']['type'] == 'button'
        assert doc.elements['adminToken']['aria-describedby'] == 'authKeyError'
        assert 'local-test-secret' not in html


def test_login_failure_then_success_and_logout(system):
    assert dispatch('GET','/api/session',deps=system)['statusCode'] == 401
    for bad in ('', 'incorrect'):
        reply=dispatch('POST','/api/session',{'token':bad},deps=system)
        assert reply['statusCode'] == 403 and 'Set-Cookie' not in reply['headers']
    reply=dispatch('POST','/api/session',{'token':'local-test-secret'},deps=system)
    assert reply['statusCode'] == 200
    cookie=reply['headers']['Set-Cookie'].split(';')[0]
    import json
    headers={'Cookie':cookie,'X-CSRF-Token':json.loads(reply['body'])['csrf']}
    assert dispatch('GET','/api/projects',headers=headers,deps=system)['statusCode']==200
    logout=dispatch('DELETE','/api/session',headers=headers,deps=system)
    assert logout['statusCode']==200 and 'Max-Age=0' in logout['headers']['Set-Cookie']
