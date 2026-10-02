from datetime import timedelta

import pytest
from sqlalchemy.orm import Session

from app import db as db_module
from app.models import Device, Photo, ServeLog, utcnow
from app.security import hash_token
from app.services import picker


@pytest.fixture
def session(settings_env):
    db_module.init_db()
    with Session(db_module.get_engine()) as s:
        yield s


@pytest.fixture
def device(session):
    d = Device(name="d", token_hash=hash_token("t"))
    session.add(d)
    session.commit()
    return d


def add_photos(session, n, **kw):
    photos = []
    for i in range(n):
        p = Photo(original_filename=f"{i}.jpg", src_width=10, src_height=10, crop_x=0, crop_y=0, crop_w=1, crop_h=1,
                  status=kw.get("status", "ready"), enabled=kw.get("enabled", True), etag=f"e{i}")
        session.add(p)
        photos.append(p)
    session.commit()
    return photos


def serve(session, device, n=1, min_advance=0):
    """호출 n회. 매 호출을 1초씩 띄워서 시각 순서가 분명하게 한다."""
    out = []
    t = utcnow()
    for i in range(n):
        out.append(picker.serve_next(session, device, t + timedelta(seconds=i), min_advance))
        session.commit()
    return out


def test_no_photos_returns_none(session, device):
    assert serve(session, device) == [None]


def test_draft_and_disabled_are_never_served(session, device):
    add_photos(session, 2, status="draft")
    add_photos(session, 2, enabled=False)
    assert serve(session, device, 3) == [None, None, None]


def test_no_repeat_until_every_photo_shown(session, device):
    photos = add_photos(session, 5)
    ids = [p.id for p in serve(session, device, 5)]
    assert sorted(ids) == sorted(p.id for p in photos)  # 한 바퀴에 전부 한 번씩


def test_new_cycle_never_repeats_previous_photo_back_to_back(session, device):
    add_photos(session, 3)
    ids = [p.id for p in serve(session, device, 30)]  # 10 사이클을 돌려도 연속 중복이 없어야 한다
    assert all(a != b for a, b in zip(ids, ids[1:]))
    for start in range(0, 30, 3):  # 3장씩 끊으면 매 사이클이 전부 다른 3장
        assert len(set(ids[start:start + 3])) == 3


def test_single_photo_repeats(session, device):
    [p] = add_photos(session, 1)
    assert [x.id for x in serve(session, device, 3)] == [p.id] * 3


def test_photo_added_mid_cycle_is_included(session, device):
    add_photos(session, 2)
    first = serve(session, device, 1)[0]
    [new] = add_photos(session, 1)
    rest = [p.id for p in serve(session, device, 2)]
    assert new.id in rest and first.id not in rest


def test_retry_guard_returns_same_photo_without_new_log(session, device):
    add_photos(session, 4)
    t = utcnow()
    a = picker.serve_next(session, device, t, 600)
    session.commit()
    b = picker.serve_next(session, device, t + timedelta(seconds=599), 600)
    session.commit()
    assert a.id == b.id
    assert session.query(ServeLog).count() == 1
    c = picker.serve_next(session, device, t + timedelta(seconds=600), 600)  # 가드 시간이 지나면 다음 사진
    session.commit()
    assert c.id != a.id and session.query(ServeLog).count() == 2


def test_guard_ignored_when_last_photo_disabled(session, device):
    add_photos(session, 3)
    t = utcnow()
    a = picker.serve_next(session, device, t, 600)
    session.commit()
    a.enabled = False
    session.commit()
    b = picker.serve_next(session, device, t + timedelta(seconds=5), 600)
    assert b is not None and b.id != a.id


def test_devices_have_independent_cycles(session, device):
    other = Device(name="o", token_hash=hash_token("o"))
    session.add(other)
    session.commit()
    add_photos(session, 3)
    ids_a = {p.id for p in serve(session, device, 3)}
    ids_b = {p.id for p in serve(session, other, 3)}
    assert len(ids_a) == len(ids_b) == 3
