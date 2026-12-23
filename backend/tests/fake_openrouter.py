"""A local stand-in for OpenRouter's chat completions endpoint."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeOpenRouter:
    def __init__(self):
        self.requests = []
        self.answers = []      # list of (status, body) or callables(request) -> (status, body)
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append({"path": self.path, "auth": self.headers["Authorization"], "body": body})
                answer = outer.answers.pop(0) if len(outer.answers) > 1 else outer.answers[0]
                status, data = answer(body) if callable(answer) else answer
                raw = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/api/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


def completion(menu: dict, finish="stop", cost=0.0123):
    return 200, {"choices": [{"finish_reason": finish, "message": {"role": "assistant", "content": json.dumps(menu)}}],
                 "usage": {"cost": cost}}


def item(name, price=None, **kw):
    return {"name": name, "name_ar": None, "description": None, "description_ar": None, "price": price, "sizes": [],
            "options": [], "photo_image": 0, "photo_box": [], "needs_review": False, "review_note": None, "review_note_ar": None} | kw


def category(name, items, **kw):
    return {"name": name, "name_ar": None, "note": None, "note_ar": None, "station": "kitchen",
            "continues_previous": False, "options": [], "items": items} | kw


def menu(categories, **kw):
    return {"is_menu": True,
            "restaurant": {"name": "Paper Name", "phone": "0100", "address": None, "prices_include_vat": True,
                           "vat_rate": 14, "service_rate": None},
            "theme": {"background": "#101820", "primary": "#f2aa4c", "accent": "#ffffff", "font": "elegant"},
            "categories": categories} | kw
