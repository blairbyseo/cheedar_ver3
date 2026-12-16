"""관리자용: 회원 한 명의 최근 며칠치 수면 원자료(30초 기록)를 엑셀 파일로 만든다(2026-12-16).

본인이 요청하면 그대로 전달할 수 있게 파일 안에는 아이디·닉네임을 넣지 않는다.
칸의 단위는 schemas/health.py 의 sensor_series 설명을 따른다.
"""

import io
from datetime import date as DateType
from datetime import datetime, timedelta, timezone

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.models.daily_sleep import DailySleep
from app.models.sleep_empty_night import SleepEmptyNight

KST = timezone(timedelta(hours=9))

_PHASES = {-1: "화면 켜짐(안 잼)", 0: "깸", 1: "얕은 잠", 2: "깊은 잠", 3: "렘"}
_EMPTY_REASONS = {
    "no_epochs": "기록 없음",
    "stopped": "앱이 2시간 이상 꺼져 있어 못 잼",
    "short_measure": "잰 시간이 2시간 미만",
    "awake": "잠으로 본 시간이 2시간 미만",
    "split": "잠이 짧게 끊겨 있음",
}
_SUMMARY = [
    ("날짜(일어난 날)", 16), ("결과", 12), ("잠든 시각", 18), ("일어난 시각", 18), ("잔 시간(분)", 12),
    ("깊은 잠(분)", 12), ("얕은 잠(분)", 12), ("렘(분)", 10), ("중간에 깬 시간(분)", 18), ("깬 횟수", 10),
    ("수면 효율(%)", 13), ("호흡수(회/분)", 14), ("숨이 잡힌 비율(%)", 17), ("숨 멈춤 의심(회)", 16),
    ("숨 얕아짐 의심(회)", 18), ("30초 기록", 12), ("결과가 없는 이유", 32), ("잰 시간(분)", 12),
    ("꺼져 있던 시간(분)", 18), ("앱 종료 이유", 30), ("앱 종료 시각", 18),
]
_EPOCHS = [
    ("날짜(일어난 날)", 16), ("시각(30초 칸의 끝)", 20), ("그 순간의 판정", 18), ("밝기(럭스)", 12),
    ("움직임 평균(mm/s²)", 20), ("움직임 최대(mm/s²)", 20), ("폰 자세(+100 화면 위, -100 엎음)", 32),
    ("소리 크기(×100만)", 18), ("소리 크기 변동(×100만)", 22), ("말소리 비율(%)", 15), ("숨 주기(초)", 12),
    ("숨 간격 변동", 14),
]
_PICKUPS = [("날짜(일어난 날)", 16), ("집은 시각", 20), ("집은 뒤 3초 동안 최대 밝기(럭스)", 34)]
# 30초 기록의 (키, 나누는 값) — _EPOCHS 의 네 번째 열부터 같은 순서
_EPOCH_KEYS = [
    ("lux", 1), ("move", 1), ("peak", 1), ("face", 1), ("rms", 1), ("rms_sd", 1),
    ("speech", 10), ("breath_ms", 1000), ("breath_cv", 1000),
]


def _kst(value: datetime | None) -> datetime | None:
    """엑셀은 시간대를 못 담으므로 한국 시각으로 바꾼 뒤 시간대를 뗀다."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(KST).replace(tzinfo=None, microsecond=0)


def _from_ms(ms: int) -> datetime:
    return _kst(datetime.fromtimestamp(ms / 1000, timezone.utc))


def _plain(text: str | None) -> str | None:
    """앱이 보낸 글자가 엑셀 수식으로 실행되지 않게 한다."""
    return text.lstrip("=+-@\t\r ") if text else None


def _sheet(wb: Workbook, title: str, columns: list[tuple[str, int]]):
    ws = wb.create_sheet(title)
    ws.append([name for name, _ in columns])
    for i, (_, width) in enumerate(columns, 1):
        ws.column_dimensions[get_column_letter(i)].width = width
        cell = ws.cell(1, i)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="44546A")
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    ws.row_dimensions[1].height = 34
    ws.freeze_panes = "B2"
    return ws


def _add_series(epochs, pickups, day: DateType, series: dict) -> None:
    start = series["start_ms"]
    for i, t in enumerate(series["t"]):
        row = [day, _from_ms(start + t * 1000), _PHASES.get(series["phase"][i])]
        for key, div in _EPOCH_KEYS:
            values = series.get(key)  # v1 기록에는 소리 항목이 없다
            value = values[i] if values else None
            row.append(value / div if value is not None and div != 1 else value)
        epochs.append(row)
    for sec, lux in series.get("pick") or []:
        pickups.append([day, _from_ms(start + sec * 1000), lux])


def build_sleep_raw_xlsx(
    first_day: DateType, last_day: DateType, nights: list[DailySleep], empties: list[SleepEmptyNight]
) -> bytes:
    wb = Workbook()
    guide = wb.active
    guide.title = "설명"
    summary = _sheet(wb, "하룻밤 요약", _SUMMARY)
    epochs = _sheet(wb, "30초 기록", _EPOCHS)
    pickups = _sheet(wb, "폰 집은 순간", _PICKUPS)

    for n in sorted(nights, key=lambda n: n.day):
        series = n.sensor_series
        rate = round(n.breathing_rate, 1) if n.breathing_rate is not None else None
        summary.append([
            n.day, "있음", _kst(n.bed_start), _kst(n.wake_end), n.asleep_minutes, n.deep_minutes,
            n.light_minutes, n.rem_minutes, n.awake_minutes, n.awakenings, n.sleep_efficiency, rate,
            n.breathing_detected_pct, n.apnea_count, n.hypopnea_count, "있음" if series else "없음",
        ])
        if series:
            _add_series(epochs, pickups, n.day, series)
    for e in sorted(empties, key=lambda e: e.started_at):
        summary.append(
            [e.day, "없음"] + [None] * 13
            + ["있음" if e.sensor_series else "없음", _EMPTY_REASONS.get(e.reason, _plain(e.reason)),
               e.measured_minutes, e.gap_minutes, _plain(e.exit_reason), _kst(e.exit_at)]
        )
        if e.sensor_series:
            _add_series(epochs, pickups, e.day, e.sensor_series)

    for ws in (summary, epochs, pickups):
        ws.auto_filter.ref = ws.dimensions
        for row in ws.iter_rows(min_row=2):
            for cell in row:
                if isinstance(cell.value, datetime):
                    cell.number_format = "yyyy-mm-dd hh:mm:ss"
                elif isinstance(cell.value, DateType):
                    cell.number_format = "yyyy-mm-dd"

    have = {n.day for n in nights} | {e.day for e in empties}
    days = [first_day + timedelta(days=i) for i in range((last_day - first_day).days + 1)]
    missing = ", ".join(f"{d.month}/{d.day}" for d in days if d not in have) or "없음"
    for row in [
        ("체다 수면 원자료", None),
        ("기간", f"{first_day} ~ {last_day} (일어난 날 기준, 시각은 모두 한국 시간)"),
        ("서버에 기록이 없는 날", missing),
        (None, None),
        ("하룻밤 요약", "밤마다 한 줄. 수면 결과가 나오지 않은 밤은 '결과'가 '없음'이고 이유가 적혀 있습니다."),
        ("30초 기록", "측정하는 동안 30초마다 한 줄. 휴대폰이 잰 값입니다."),
        ("폰 집은 순간", "엎어 둔 휴대폰을 집은 시각. 없는 밤도 있습니다."),
        (None, None),
        ("그 순간의 판정", "30초마다 소리로 판정한 값입니다. 요약은 앞뒤 흐름을 보고 다시 정리한 값이라 이 열을 더해도 요약과 같지 않습니다."),
        ("화면 켜짐(안 잼)", "휴대폰을 쓰는 동안은 재지 않아 나머지 칸이 비어 있습니다."),
        ("움직임", "휴대폰이 흔들린 정도. 클수록 많이 움직인 것입니다."),
        ("폰 자세", "+100은 화면이 위, -100은 엎어 놓은 상태, 0은 세워 둔 상태입니다."),
        ("소리 크기·변동", "서로 비교하는 용도의 숫자이며 데시벨이 아닙니다. 녹음 파일은 저장하지 않습니다."),
        ("말소리 비율", "말소리가 있을 만한 소리 대역의 비율. 실제 대화를 뜻하지는 않습니다."),
        ("숨 주기·간격 변동", "소리에서 찾은 숨 한 번의 길이와 고르지 않은 정도. 못 찾으면 비어 있습니다."),
        (None, None),
        ("주의", "수면 단계, 호흡수, 숨 멈춤·얕아짐 의심 횟수는 휴대폰으로 추정한 값이며 정확도가 검증되지 않았습니다. 의학적 진단으로 볼 수 없습니다."),
    ]:
        guide.append(row)
    guide.column_dimensions["A"].width = 26
    guide.column_dimensions["B"].width = 95
    for a, b in guide.iter_rows():
        a.font = Font(bold=True, size=15 if a.row == 1 else 11)
        a.alignment = Alignment(vertical="top")
        b.alignment = Alignment(wrap_text=True, vertical="top")

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
