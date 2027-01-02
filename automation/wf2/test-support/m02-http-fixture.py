from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit


ROUTES = {
    "/200-list": (
        200, b'[{"probe":"list"}]', "application/json", {}
    ),
    "/200-empty-list": (
        200, b"[]", "application/json", {}
    ),
    "/200-object": (
        200, b'{"probe":true}', "application/json", {}
    ),
    "/200-number": (
        200, b"42", "application/json", {}
    ),
    "/200-boolean": (
        200, b"true", "application/json", {}
    ),
    "/200-null": (
        200, b"null", "application/json", {}
    ),
    "/200-json-string": (
        200, b'"texto-json"', "application/json", {}
    ),
    "/200-text": (
        200, b"texto plano de prueba", "text/plain; charset=utf-8", {}
    ),
    "/200-empty": (
        200, b"", "application/json", {}
    ),
    "/status-400": (
        400, b"Error 400 simulado", "text/plain; charset=utf-8", {}
    ),
    "/status-302": (
        302, b"Redireccion simulada", "text/plain; charset=utf-8",
        {"Location": "/200-list"},
    ),
}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = urlsplit(self.path).path

        status, body, content_type, extra_headers = ROUTES.get(
            path,
            (404, b"Ruta no encontrada", "text/plain; charset=utf-8", {}),
        )

        print(
            f"M02_FIXTURE method=GET path={path} status={status}",
            flush=True,
        )

        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-CargoFlow-Test-Source", "m02-fixture")

        for name, value in extra_headers.items():
            self.send_header(name, value)

        self.end_headers()

        if body:
            self.wfile.write(body)

    def log_message(self, format_string, *args):
        print(f"M02_HTTP {format_string % args}", flush=True)


if __name__ == "__main__":
    server = ThreadingHTTPServer(("0.0.0.0", 8080), Handler)
    print("M02 fixture listening on 0.0.0.0:8080", flush=True)
    server.serve_forever()
