from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from app.services.schedule import next_sleep_seconds

KST = ZoneInfo("Asia/Seoul")
TIMES = ["07:00", "18:00"]


def at(h, m=0, s=0, day=2):
    return datetime(2026, 10, day, h, m, s, tzinfo=KST)


def test_trd_example_after_morning_refresh():
    # 07:00:40 호출 → 18:00 까지 10h59m20s + 마진 60s
    assert next_sleep_seconds(at(7, 0, 40), TIMES, KST) == 39_620


def test_trd_example_woke_early_skips_to_next_day():
    # 17:50 (18:00 보다 10분 일찍) → 18:00 은 이미 온 것으로 보고 다음날 07:00 까지
    assert next_sleep_seconds(at(17, 50), TIMES, KST) == 47_460


def test_early_tolerance_boundary():
    # 정확히 20분 전 = 허용 범위 안(<=) → 다음 시각, 20분 1초 전 = 밖 → 이번 시각
    assert next_sleep_seconds(at(17, 40), TIMES, KST) == 13 * 3600 + 20 * 60 + 60
    assert next_sleep_seconds(at(17, 39, 59), TIMES, KST) == 20 * 60 + 1 + 60


def test_crosses_midnight():
    assert next_sleep_seconds(at(23, 0), TIMES, KST) == 8 * 3600 + 60  # 다음날 07:00


def test_single_refresh_time():
    assert next_sleep_seconds(at(7, 1), ["07:00"], KST) == 23 * 3600 + 59 * 60 + 60


def test_unsorted_times_and_utc_input():
    now_utc = at(7, 0, 40).astimezone(UTC)  # 같은 순간을 UTC 로 줘도 결과 동일
    assert next_sleep_seconds(now_utc, ["18:00", "07:00"], KST) == 39_620


def test_min_sleep_floor():
    # 18:00 까지 60초 남았고 이른 기상 허용이 없으면 60초 → 바닥값 7200 으로 올라간다
    now = at(17, 59)
    assert next_sleep_seconds(now, TIMES, KST, early_tolerance_sec=0, wake_margin_sec=0, min_sleep_sec=7200) == 7200
    assert next_sleep_seconds(now, TIMES, KST, early_tolerance_sec=0, wake_margin_sec=0, min_sleep_sec=30) == 60
