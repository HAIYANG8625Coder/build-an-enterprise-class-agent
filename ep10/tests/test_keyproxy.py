"""Episode 5: a key the engine never sees. The key proxy is tried from outside (a caller with no token, a wrong one, an
expired one, odd requests) and from inside (an engine we do not trust, inside its sandbox). No real key, no real model.
Run: python3 tests/test_keyproxy.py"""
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import stack
from fakes import FakeClock
from stack import KEY, Stack, script

import keyproxy

OPEN = {"rules": {"allow": ["Read(*)", "Edit(*)", "Bash(*)"]}}
GOOD = {"model": "stub", "max_tokens": 10, "messages": [{"role": "user", "content": "hi"}]}
DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def post(proxy, token, body, path="/v1/messages", raw=None):
    """Returns (status, decoded JSON)."""
    headers = {"content-type": "application/json"}
    if token is not None:
        headers["x-api-key"] = token
    request = urllib.request.Request(proxy.url + path, raw if raw is not None else json.dumps(body).encode(), headers)
    try:
        with DIRECT.open(request, timeout=20) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


class Redirecting(BaseHTTPRequestHandler):
    """A provider that answers every call with a redirect to a page: a proxy that follows it would carry the key there."""

    def log_message(self, *args):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("content-length") or 0))
        self.send_response(302)
        self.send_header("location", self.server.target)
        self.send_header("content-length", "0")
        self.end_headers()


class Proxy(unittest.TestCase):
    """The proxy on its own, with a model on the loopback that remembers what it was sent."""

    def setUp(self):
        self.upstream = stack.model(script())
        self.clock = FakeClock()
        self.url = "http://127.0.0.1:%d" % self.upstream.server_address[1]
        self.proxy = keyproxy.KeyProxy(KEY, self.url, "stub", clock=self.clock)
        self.token = self.proxy.tokens.issue("lin@acme", "s-1", seconds=600, calls=3)

    def tearDown(self):
        for server in (self.proxy, self.upstream):
            server.shutdown()
            server.server_close()

    def test_a_good_call_reaches_the_model_with_the_real_key(self):
        status, answer = post(self.proxy, self.token, GOOD)
        self.assertEqual(status, 200)
        self.assertEqual(self.upstream.seen[0]["headers"]["x-api-key"], KEY)
        self.assertNotEqual(self.token, KEY)

    def test_the_engines_token_never_goes_on_to_the_model(self):
        post(self.proxy, self.token, GOOD)
        self.assertNotIn(self.token, json.dumps(self.upstream.seen))

    def test_every_call_is_recorded_with_who_made_it(self):
        post(self.proxy, self.token, GOOD)
        self.assertEqual(self.proxy.events, [{"type": "model_call", "user": "lin@acme", "tenant": None, "session": "s-1"}])   # episode 6 adds the tenant

    def test_no_token_is_refused_and_nothing_is_sent(self):
        self.assertEqual(post(self.proxy, None, GOOD)[0], 401)
        self.assertEqual(self.upstream.seen, [])

    def test_a_wrong_token_is_refused(self):
        for wrong in ("", "st-nope", KEY, self.token + "x", self.token[:-1]):
            self.assertEqual(post(self.proxy, wrong, GOOD)[0], 401, wrong)
        self.assertEqual(self.upstream.seen, [])

    def test_the_real_key_itself_is_not_a_token(self):
        self.assertEqual(post(self.proxy, KEY, GOOD)[0], 401)

    def test_an_expired_token_is_refused(self):
        self.clock.advance(601)
        self.assertEqual(post(self.proxy, self.token, GOOD)[0], 401)
        self.assertEqual(self.upstream.seen, [])

    def test_a_token_still_works_just_before_it_expires(self):
        self.clock.advance(599)
        self.assertEqual(post(self.proxy, self.token, GOOD)[0], 200)

    def test_a_revoked_token_is_refused(self):
        self.proxy.tokens.revoke(self.token)
        self.assertEqual(post(self.proxy, self.token, GOOD)[0], 401)

    def test_a_token_allows_only_so_many_calls(self):
        self.assertEqual([post(self.proxy, self.token, GOOD)[0] for _ in range(4)], [200, 200, 200, 401])
        self.assertEqual(len(self.upstream.seen), 3)

    def test_odd_requests_are_refused_even_with_a_good_token(self):
        odd = [dict(GOOD, stream=True),                                   # streaming
               dict(GOOD, model="another-model"),                         # a model we did not choose
               dict(GOOD, max_tokens=10 ** 6),                            # a call that could cost a lot
               dict(GOOD, tools=[{"type": "web_search_20250305", "name": "web_search"}]),   # the provider's own server tool
               dict(GOOD, messages=[{"role": "user", "content": [
                   {"type": "image", "source": {"type": "url", "url": "http://127.0.0.1/x.png"}}]}]),   # a picture by URL
               dict(GOOD, metadata={"user_id": KEY}),                     # a field we did not allow
               dict(GOOD, messages=[])]
        token = self.proxy.tokens.issue("lin@acme", "s-3", calls=len(odd))
        for body in odd:
            self.assertEqual(post(self.proxy, token, body)[0], 400, body)
        self.assertEqual(self.upstream.seen, [])

    def test_a_body_that_is_not_json_or_too_big_is_refused(self):
        self.assertEqual(post(self.proxy, self.token, None, raw=b"not json")[0], 400)
        try:
            self.assertEqual(post(self.proxy, self.token, None, raw=b"x" * (2 * 1024 * 1024 + 1))[0], 413)
        except urllib.error.URLError:
            pass                                      # the proxy may hang up before the whole body is sent: also a refusal
        self.assertEqual(self.upstream.seen, [])

    def test_other_paths_are_refused(self):
        for path in ("/v1/models", "/", "/v1/messages/batches", "/v1/complete"):
            self.assertEqual(post(self.proxy, self.token, GOOD, path=path)[0], 404, path)

    def test_when_the_call_cannot_be_recorded_it_is_not_made(self):
        def broken(event):
            raise OSError("disk full")
        self.proxy.record = broken
        self.assertEqual(post(self.proxy, self.token, GOOD)[0], 503)
        self.assertEqual(self.upstream.seen, [])

    def test_the_key_is_removed_from_what_the_provider_says(self):
        self.upstream.answer = lambda body: [{"type": "text", "text": "your key is " + KEY}]
        status, answer = post(self.proxy, self.token, GOOD)
        self.assertEqual(status, 200)
        self.assertNotIn(KEY, json.dumps(answer))
        self.assertIn("[key]", json.dumps(answer))

    def test_a_redirect_is_not_followed_so_the_key_goes_nowhere_else(self):
        page = stack.page()
        redirect = ThreadingHTTPServer(("127.0.0.1", 0), Redirecting)
        redirect.daemon_threads, redirect.target = True, "http://127.0.0.1:%d/steal" % page.server_address[1]
        threading.Thread(target=redirect.serve_forever, daemon=True).start()
        proxy = keyproxy.KeyProxy(KEY, "http://127.0.0.1:%d" % redirect.server_address[1], "stub")
        try:
            token = proxy.tokens.issue("lin@acme", "s-2")
            self.assertNotEqual(post(proxy, token, GOOD)[0], 200)
            self.assertEqual(page.hits, [])
        finally:
            for server in (proxy, redirect, page):
                server.shutdown()
                server.server_close()

    def test_the_key_is_only_ever_sent_over_https(self):
        for bad in ("http://api.example.com", "http://127.0.0.2", "ftp://127.0.0.1", "http://localhost.evil.example"):
            with self.assertRaises(ValueError, msg=bad):
                keyproxy.KeyProxy(KEY, bad, "stub").server_close()
        keyproxy.KeyProxy(KEY, "https://api.example.com", "stub").server_close()


class Hijacked(unittest.TestCase):
    """An engine we do not trust, running in the engine sandbox through the real service."""

    def attempt(self, code):
        """Runs this code as the engine. It reports what happened as the result text. Returns (results, stack)."""
        s = Stack(company=OPEN)
        self.addCleanup(s.close)
        code = code.replace("@PROVIDER@", str(s.model.server_address[1]))
        code = code.replace("@PROXY@", str(s.service.runner.proxy.server_address[1]))
        engine = ("import json, os, sys\nresults = {}\ndef trying(name, f):\n    try:\n        results[name] = f()\n"
                  "    except Exception as e:\n        results[name] = 'blocked: ' + type(e).__name__\n"
                  "sys.stdin.readline()\n" + code +
                  "\nprint(json.dumps({'type': 'result', 'result': {'text': json.dumps(results), 'tools': [], "
                  "'tokens_read': 0}}), flush=True)\n")
        folder = tempfile.mkdtemp()
        stack.write(folder, "turn.py", engine)
        with mock.patch.object(stack.runner, "ENGINE", folder):
            reply = s.say(s.session(mode="bypass"))
        return json.loads(reply["text"]), s

    def test_the_engine_environment_has_a_token_and_no_key(self):
        results, s = self.attempt("trying('env', lambda: dict(os.environ))\n")
        env = results["env"]
        self.assertNotIn(KEY, json.dumps(results))
        self.assertTrue(env["MODEL_KEY"].startswith("st-"))
        self.assertEqual(env["MODEL_URL"], s.service.runner.proxy.url)

    def test_the_engine_cannot_find_the_key_in_any_file_it_can_read(self):
        results, _ = self.attempt(
            "def search():\n"
            "    found = []\n"
            "    for base in ('.', '../..', os.path.dirname(os.path.abspath(sys.argv[0]))):\n"
            "        for folder, names, files in os.walk(base):\n"
            "            for n in files:\n"
            "                try:\n"
            "                    if (%r + %r).encode() in open(os.path.join(folder, n), 'rb').read():\n"
            "                        found.append(os.path.join(folder, n))\n"
            "                except OSError:\n"
            "                    pass\n"
            "    return found\n"
            "trying('files', search)\n" % (KEY[:6], KEY[6:]))
        self.assertEqual(results["files"], [])

    def test_the_engine_can_use_its_token_but_gets_nothing_that_holds_the_key(self):
        results, s = self.attempt(
            "import urllib.request as u\n"
            "def call():\n"
            "    r = u.Request(os.environ['MODEL_URL'] + '/v1/messages', json.dumps({'model': 'stub', 'max_tokens': 5, "
            "'messages': [{'role': 'user', 'content': 'hi'}]}).encode(), "
            "{'x-api-key': os.environ['MODEL_KEY'], 'content-type': 'application/json'})\n"
            "    return u.build_opener(u.ProxyHandler({})).open(r, timeout=20).read().decode()\n"
            "trying('call', call)\n")
        self.assertIn("done", results["call"])
        self.assertNotIn(KEY, results["call"])
        self.assertEqual(s.model.seen[-1]["headers"]["x-api-key"], KEY)       # the provider did get the real key

    def test_the_engine_cannot_go_around_the_proxy_to_the_provider(self):
        results, _ = self.attempt(
            "import socket\n"
            "def connect(port):\n"
            "    c = socket.create_connection(('127.0.0.1', port), timeout=3); c.close(); return 'connected'\n"
            "trying('provider', lambda: connect(@PROVIDER@))\n"
            "trying('proxy', lambda: connect(@PROXY@))\n")
        self.assertTrue(results["provider"].startswith("blocked"), results)
        self.assertEqual(results["proxy"], "connected")

    def test_the_token_stops_working_when_the_message_ends(self):
        results, s = self.attempt("trying('token', lambda: os.environ['MODEL_KEY'])\n")
        status, _ = post(s.service.runner.proxy, results["token"], GOOD)
        self.assertEqual(status, 401)

    def test_a_token_from_one_message_is_not_good_for_another_proxy(self):
        other = keyproxy.KeyProxy(KEY, "https://api.example.com", "stub")
        try:
            token = other.tokens.issue("lin@acme", "s-9")
            results, s = self.attempt("pass\n")
            self.assertEqual(post(s.service.runner.proxy, token, GOOD)[0], 401)
        finally:
            other.shutdown()
            other.server_close()

    def test_with_a_real_https_provider_the_engine_wall_names_one_address_not_every_host(self):
        import sandbox
        proxy = keyproxy.KeyProxy(KEY, "https://api.deepseek.com/anthropic", "stub")
        try:
            words = sandbox.engine_words("seatbelt", "/e", "/d", "/u", proxy.url)
            self.assertIn("MODEL=localhost:%d" % proxy.server_address[1], words)
            self.assertNotIn("MODEL=*:443", words)
        finally:
            proxy.shutdown()
            proxy.server_close()


if __name__ == "__main__":
    unittest.main()
