"""X-Sleep-Seconds 계산 (TRD §5.6). 서버는 권장값만 안내하고, 실제 기상은 디바이스가 정한다."""

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo


def next_sleep_seconds(
    now: datetime,
    refresh_times: list[str],
    tz: ZoneInfo,
    *,
    early_tolerance_sec: int = 1200,
    wake_margin_sec: int = 60,
    min_sleep_sec: int = 60,
) -> int:
    """now(aware) 이후 가장 가까운 갱신 시각까지 남은 초 + 마진.

    갱신 시각보다 early_tolerance_sec 이내로 일찍 깼으면(타이머 오차) 그 시각은 이미 온 것으로 보고 다음 시각을 안내한다.
    """
    local = now.astimezone(tz)
    slots = sorted(time(int(t[:2]), int(t[3:5])) for t in refresh_times)

    upcoming: list[datetime] = []
    for day in range(3):  # 오늘~모레면 항상 두 개 이상 확보된다
        d = local.date() + timedelta(days=day)
        upcoming += [datetime.combine(d, s, tzinfo=tz) for s in slots]
    upcoming = [t for t in sorted(upcoming) if t > local]

    target = upcoming[0]
    if (target - local).total_seconds() <= early_tolerance_sec:
        target = upcoming[1]

    seconds = (target.astimezone(UTC) - now.astimezone(UTC)).total_seconds() + wake_margin_sec
    return max(int(seconds), min_sleep_sec)
