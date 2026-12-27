"""시험용 가짜 S3 — **비공개 버킷**처럼 동작한다.

서명된 주소(SigV4)를 AWS 문서의 계산법대로 직접 다시 계산해 확인하고, 만료도 본다.
서명이 없거나 틀리거나 만료되면 진짜 S3 처럼 403 이다. boto3 의 PUT·DELETE 도 받는다.
"""
import hashlib
import hmac
import http.client
import re
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, quote, unquote, urlsplit

KEY_ID, SECRET = "test-key-id", "test-secret"


class FakeS3:
    def __init__(self, port: int = 0):
        self.objects: dict[tuple[str, str], tuple[bytes, str]] = {}
        self.fail_deletes = False
        self.clock_offset = timedelta(0)  # 시간을 앞으로 돌려 만료를 시험한다
        self.log: list[tuple[str, str, int]] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def _target(self):
                host = self.headers["Host"].split(":")[0]
                path = unquote(urlsplit(self.path).path).lstrip("/")
                m = re.match(r"^(.+)\.s3\.[a-z0-9-]+\.amazonaws\.com$", host)
                bucket, key = (m[1], path) if m else tuple(path.split("/", 1))
                return host, bucket, key

            def _reply(self, code, body=b"", ctype="application/xml"):
                fake.log.append((self.command, self._target()[2], code))
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _denied(self, code="AccessDenied"):
                self._reply(403, f"<Error><Code>{code}</Code></Error>".encode())

            def do_GET(self):
                host, bucket, key = self._target()
                if (why := fake.check_signature(host, self.path)) is not None:
                    return self._denied(why)
                obj = fake.objects.get((bucket, key))
                if obj is None:
                    return self._reply(404, b"<Error><Code>NoSuchKey</Code></Error>")
                self._reply(200, *obj)

            def _signed_header(self):
                return f"Credential={KEY_ID}/" in self.headers.get("Authorization", "")

            def do_PUT(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                if not self._signed_header():
                    return self._denied()
                _, bucket, key = self._target()
                fake.objects[(bucket, key)] = (body, self.headers.get("Content-Type", ""))
                self._reply(200)

            def do_DELETE(self):
                if fake.fail_deletes or not self._signed_header():
                    return self._denied()
                _, bucket, key = self._target()
                fake.objects.pop((bucket, key), None)
                self._reply(204)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def check_signature(self, host: str, raw_path: str) -> str | None:
        """문제가 없으면 None, 있으면 S3 오류 코드."""
        parts = urlsplit(raw_path)
        query = dict(parse_qsl(parts.query, keep_blank_values=True))
        signature = query.pop("X-Amz-Signature", None)
        if signature is None:
            return "AccessDenied"
        key_id, day, region, service, _ = query["X-Amz-Credential"].split("/")
        canonical_query = "&".join(
            f"{quote(k, safe='-_.~')}={quote(v, safe='-_.~')}" for k, v in sorted(query.items())
        )
        canonical = "\n".join(
            ["GET", parts.path, canonical_query, f"host:{host}\n", "host", "UNSIGNED-PAYLOAD"]
        )
        to_sign = "\n".join(
            [
                "AWS4-HMAC-SHA256",
                query["X-Amz-Date"],
                f"{day}/{region}/{service}/aws4_request",
                hashlib.sha256(canonical.encode()).hexdigest(),
            ]
        )
        k = f"AWS4{SECRET}".encode()
        for part in (day, region, service, "aws4_request"):
            k = hmac.new(k, part.encode(), hashlib.sha256).digest()
        expected = hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()
        if key_id != KEY_ID or not hmac.compare_digest(expected, signature):
            return "SignatureDoesNotMatch"
        signed_at = datetime.strptime(query["X-Amz-Date"], "%Y%m%dT%H%M%SZ").replace(
            tzinfo=timezone.utc
        )
        now = datetime.now(timezone.utc) + self.clock_offset
        if now > signed_at + timedelta(seconds=int(query["X-Amz-Expires"])):
            return "AccessDenied"
        return None

    def fetch(self, url: str) -> int:
        """브라우저가 <img> 로 여는 것처럼 요청한다(쿠키 없음). 상태 코드만 돌려준다."""
        parts = urlsplit(url)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            target = parts.path + (f"?{parts.query}" if parts.query else "")
            conn.request("GET", target, headers={"Host": parts.hostname})
            res = conn.getresponse()
            res.read()
            return res.status
        finally:
            conn.close()
