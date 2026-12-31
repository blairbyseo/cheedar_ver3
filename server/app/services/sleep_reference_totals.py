"""워치 수면 기록(sleep_reference_sessions) 한 줄의 단계별 분 합계 — 관리자 화면과 워치 시트가 같이 쓴다."""

from app.models.sleep_reference import SleepReferenceSession


def reference_totals(r: SleepReferenceSession) -> dict:
    """워치 기록 한 줄의 단계별 분 합계. 단계 없이 '잔 구간'만 온 기록은 전체가 잔 시간."""
    stages = r.stages or []
    secs: dict[str, int] = {}
    for st in stages:
        secs[st["st"]] = secs.get(st["st"], 0) + (st["e"] - st["s"])
    if stages:
        asleep = sum(secs.get(k, 0) for k in ("light", "deep", "rem", "asleep"))
    else:
        asleep = round((r.end_at - r.start_at).total_seconds())
    return {
        "asleep_minutes": asleep // 60,
        "awake_minutes": (secs.get("awake", 0) + secs.get("inBed", 0)) // 60,
        "light_minutes": secs.get("light", 0) // 60,
        "deep_minutes": secs.get("deep", 0) // 60,
        "rem_minutes": secs.get("rem", 0) // 60,
        "has_stages": any(k in secs for k in ("light", "deep", "rem")),
    }
