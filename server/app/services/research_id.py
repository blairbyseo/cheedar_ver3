"""연구 ID — 워치 모니터링 시트에서 회원 대신 쓰는 이름(예: P3F9A1C07).

users.id 를 그대로 쓰지 않는다. 운영팀 시트의 숨은 목록('_시트4_목록')에 users.id 와 아이디가 함께
있어서, users.id 로 만든 ID 는 운영팀 시트를 보는 사람이 바로 되짚을 수 있기 때문이다.
그래서 서버 비밀값(SECRET_KEY)으로 HMAC 을 걸어, 서버 밖에서는 계산할 수 없게 한다.
연구 ID ↔ 회원 대응은 관리자 회원 상세 화면에서만 본다.

주의: SECRET_KEY 를 바꾸면 모든 연구 ID 가 바뀐다(로그인도 모두 풀린다).
"""

import hashlib
import hmac

from app.core.config import get_settings


def research_id(user_pk: int) -> str:
    key = get_settings().secret_key.encode()
    digest = hmac.new(key, f"wearable-research:{user_pk}".encode(), hashlib.sha256).hexdigest()
    return "P" + digest[:8].upper()
