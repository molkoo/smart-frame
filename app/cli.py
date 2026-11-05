"""운영 보조 명령.

    python -m app.cli hash-password          # ADMIN_PASSWORD_HASH 값 생성
    python -m app.cli create-device 거실액자   # 디바이스 등록 + 토큰 출력(한 번만)
"""

import argparse
import getpass
import sys

from sqlalchemy.orm import Session

from .config import get_settings
from .db import get_engine, init_db
from .models import Device
from .security import hash_password, new_device_token


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("hash-password")
    cd = sub.add_parser("create-device")
    cd.add_argument("name")
    args = parser.parse_args(argv)

    if args.cmd == "hash-password":
        pw = getpass.getpass("관리자 비밀번호: ")
        if pw != getpass.getpass("한 번 더: "):
            print("비밀번호가 일치하지 않습니다.", file=sys.stderr)
            return 1
        h = hash_password(pw)
        print(f"# .env 용:
ADMIN_PASSWORD_HASH='{h}'")  # $ 때문에 작은따옴표 필수
        print(f"# docker-compose.yml(Portainer) environment 용:
      ADMIN_PASSWORD_HASH: '{h.replace('$', '$$')}'")
        return 0

    settings = get_settings()
    init_db()
    token, token_hash = new_device_token()
    with Session(get_engine()) as db:
        device = Device(name=args.name, token_hash=token_hash, refresh_times=settings.default_refresh_times.split(","))
        db.add(device)
        db.commit()
        print(f"device id: {device.id}\ntoken (이번에만 표시): {token}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
