"""Private TLS peer for the Docker test only. Use the standard library from the image."""

import hashlib
import hmac
import json
import ssl
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import TypeGuard

ROOT = Path("/peer")
_DECODE: Callable[[bytes], object] = json.loads


def _matches(name: str, header: str) -> bool:
    expected = (ROOT / name).read_bytes()
    return hmac.compare_digest(
        hashlib.sha256(header.encode()).digest(), expected
    )


def _mapping(value: object) -> TypeGuard[dict[object, object]]:
    return isinstance(value, dict)


def _texts(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _chat(turns: object) -> bool:
    return _texts(turns) and any(
        _mapping(turn)
        and turn.get("role") == "user"
        and "Reply with the single word Paris." in str(turn.get("content"))
        for turn in turns
    )


class Peer(BaseHTTPRequestHandler):
    """Enforce two distinct credentials and a separate wire format per route."""

    def log_message(self, format: str, *args: object) -> None:
        """Suppress default request logging."""

    def do_POST(self) -> None:
        """Respond with protocol-shaped synthetic outputs only for valid calls."""
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 < size <= 1_048_576:
            self.send_error(413)
            return
        body = _DECODE(self.rfile.read(size))
        if not _mapping(body):
            self.send_error(400)
            return
        authorization = self.headers.get("Authorization", "")
        result: dict[str, object]
        if (
            self.path == "/v1/embeddings"
            and self.headers.get("Host") == "embeddings.example.test:8443"
            and _matches(
                "rotated-embedding"
                if body.get("input") == ["rotated"]
                else "embedding",
                authorization,
            )
            and body.get("model") == "text-embedding-3-small"
            and body.get("dimensions") == 1024
        ):
            inputs = body.get("input")
            if not _texts(inputs) or not 1 <= len(inputs) <= 32:
                self.send_error(400)
                return
            result = {
                "object": "list",
                "model": body["model"],
                "data": [
                    {
                        "object": "embedding",
                        "index": i,
                        "embedding": [float(i == j) for j in range(1024)],
                    }
                    for i in reversed(range(len(inputs)))
                ],
                "usage": {"prompt_tokens": 4, "total_tokens": 4},
            }
        elif (
            self.path == "/v1/rerank"
            and self.headers.get("Host") == "embeddings.example.test:8443"
            and _matches("reranking", authorization)
            and body.get("model") == "rank-test"
            and body.get("documents") == ["Paris", "Banana"]
            and body.get("top_n") == 2
        ):
            result = {
                "results": [
                    {"index": 1, "relevance_score": 0.1},
                    {"index": 0, "relevance_score": 0.9},
                ]
            }
        elif (
            self.path == "/v1/chat/completions"
            and self.headers.get("Host") == "mistral.example.test:8443"
            and _matches("generation", authorization)
            and body.get("model") == "mistral-small-latest"
            and _chat(body.get("messages"))
        ):
            result = {
                "object": "chat.completion",
                "id": "test",
                "created": 1,
                "model": body["model"],
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "Paris"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 8,
                    "completion_tokens": 1,
                    "total_tokens": 9,
                },
            }
        else:
            self.send_error(403)
            return
        payload = json.dumps(result).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


if __name__ == "__main__":
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    tls.load_cert_chain(ROOT / "cert.pem", ROOT / "key.pem")
    with HTTPServer(("0.0.0.0", 8443), Peer) as server:
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        server.serve_forever()
