"""A local stand-in for the Gemini HTTP API, so the real client code is exercised offline."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading

KEY = 'AIzaSyTestKeyForUnitTests000000000000'


def error(status, message, reason='INVALID_ARGUMENT', details=()):
    return status, {'error': {'code': status, 'message': message, 'status': reason, 'details': list(details)}}


def rate_limit(quota_id, delay='0.01s', message='You exceeded your current quota'):
    return error(429, message, 'RESOURCE_EXHAUSTED', [
        {'@type': 'type.googleapis.com/google.rpc.QuotaFailure', 'violations': [{'quotaId': quota_id}]},
        {'@type': 'type.googleapis.com/google.rpc.RetryInfo', 'retryDelay': delay}])


def call(name, args, tokens=100, **part):
    return 200, {'candidates': [{'content': {'role': 'model', 'parts': [
        {'functionCall': {'name': name, 'args': args, 'id': 'c-' + name}, 'thoughtSignature': 'SIG', **part}]},
        'finishReason': 'STOP'}],
        'usageMetadata': {'promptTokenCount': tokens, 'cachedContentTokenCount': 40,
                          'candidatesTokenCount': 7, 'thoughtsTokenCount': 3}}


def text(value):
    return 200, {'candidates': [{'content': {'role': 'model', 'parts': [{'text': value}]}, 'finishReason': 'STOP'}]}


class FakeGemini:
    """`replies`: list used in order, or a function (path, body) -> (status, json)."""

    def __init__(self, replies=(), models=('gemini-3.5-flash-lite',)):
        self.replies = replies if callable(replies) else list(replies)
        self.models = models
        self.requests = []   # (path, headers, body)
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def _answer(self, body):
                fake.requests.append((self.path, dict(self.headers), body))
                if self.headers.get('x-goog-api-key') != KEY:
                    status, value = error(400, 'API key not valid. Please pass a valid API key.', details=[
                        {'@type': 'type.googleapis.com/google.rpc.ErrorInfo', 'reason': 'API_KEY_INVALID'}])
                elif body is None:
                    status, value = 200, {'models': [
                        {'name': 'models/' + name, 'supportedGenerationMethods': ['generateContent']} for name in fake.models]}
                elif callable(fake.replies):
                    status, value = fake.replies(self.path, body)
                else:
                    status, value = fake.replies.pop(0) if fake.replies else error(500, 'no scripted reply')
                data = json.dumps(value).encode()
                self.send_response(status)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self._answer(None)

            def do_POST(self):
                self._answer(json.loads(self.rfile.read(int(self.headers['Content-Length']))))

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = f'http://127.0.0.1:{self.server.server_port}/v1beta'
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    @property
    def bodies(self):
        return [body for _, _, body in self.requests if body is not None]
