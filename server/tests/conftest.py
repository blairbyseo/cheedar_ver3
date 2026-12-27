import sys
from pathlib import Path

# server/ 를 sys.path에 넣어 app.* 임포트 가능하게 한다.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# 시험은 진짜 AWS 에 닿지 않는다: 가짜 키만 쓰고 이 컴퓨터의 AWS 설정은 읽지 않는다.
# (app 을 임포트하기 전에 정해야 한다)
import os  # noqa: E402

os.environ.update(
    AWS_ACCESS_KEY_ID="test-key-id",
    AWS_SECRET_ACCESS_KEY="test-secret",
    AWS_EC2_METADATA_DISABLED="true",
    AWS_SHARED_CREDENTIALS_FILE=os.devnull,
    AWS_CONFIG_FILE=os.devnull,
)
os.environ.pop("AWS_SESSION_TOKEN", None)
os.environ.pop("AWS_PROFILE", None)
