from zoneinfo import ZoneInfo, available_timezones


def is_valid_timezone(name: str) -> bool:
    try:
        ZoneInfo(name)
        return True
    except Exception:
        return False


def list_timezones() -> list[str]:
    return sorted(available_timezones())
