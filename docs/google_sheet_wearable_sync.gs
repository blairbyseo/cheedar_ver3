/**
 * 체다 → 구글시트 '워치 수면 모니터링' 자동 동기화 (Google Apps Script)
 *
 * 운영팀의 '체다 사용자 데이터' 시트(google_sheet_sync.gs)와 **다른 시트**에 붙인다.
 * 연구진 계정만 공유하고, '링크가 있는 모든 사용자' 공유는 끈다.
 *
 * 설치 (새 구글시트에서 한 번만):
 *  1) [확장 프로그램] → [Apps Script] → 이 파일 내용을 통째로 붙여넣고 저장
 *  2) 왼쪽 톱니바퀴 [프로젝트 설정] → 맨 아래 [스크립트 속성] → 속성 추가
 *       SYNC_TOKEN = (서버 .env 의 SHEET_SYNC_WEARABLE_TOKEN 값 — 운영팀 시트 토큰과 다름)
 *  3) 위쪽 함수 선택에서 setupTrigger 고르고 [실행] → 권한 허용
 *     → 바로 한 번 동기화하고, 그 뒤로 매일 아침 9시쯤 자동 실행
 *     (워치 기록은 참여자가 체다를 열 때만 넘어오므로 하루 한 번이면 충분하다)
 *
 * 시트 (매번 통째로 다시 쓴다):
 *  - '참여자 현황': 한 사람 = 한 줄. 오래 끊긴 사람이 맨 위.
 *      상태 — 정상 / 확인 필요(마지막 워치 수면 기록이 2일 이상 전) / 끊김(7일 이상) / 수면 기록 없음
 *      '확인 필요'는 주황, '끊김'·'수면 기록 없음'은 빨강으로 칠한다 → 참여자 가이드 '이럴 땐'을 보내면 된다.
 *  - '밤별 기록': 워치 수면 기록 하나 = 한 줄. 같은 밤 폰 측정이 있는지(κ 비교에 쓸 수 있는 밤).
 *  - '일별 요약': 최근 30일, 하루 = 한 줄.
 *
 * 사람은 연구 ID(예: P3F9A1C07)로만 나온다. 누가 누구인지는 체다 관리자 회원 상세 화면에서만 본다.
 * 글자 칸이 = + - @ 로 시작하면 앞에 ' 를 붙여 수식으로 실행되지 않게 한다.
 */

const SYNC_URL = 'https://api.cheddar-care.com/api/sheet-sync/wearable';
const SHEETS = [
  { key: 'participants', name: '참여자 현황' },
  { key: 'nights', name: '밤별 기록' },
  { key: 'daily', name: '일별 요약' },
];
const RUN_HOUR = 9; // 매일 이 시각(시트 시간대) 무렵

const STYLE = {
  font: 'Arial',
  size: 10,
  color: '#202124',
  headerBg: '#f1f3f4',
  border: '#dadce0',
  warnBg: '#fde7c8', // 확인 필요
  badBg: '#f8d0cc', // 끊김 · 수면 기록 없음
};

function syncWearable() {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(30 * 1000)) return;
  try {
    const token = PropertiesService.getScriptProperties().getProperty('SYNC_TOKEN');
    if (!token) throw new Error('스크립트 속성 SYNC_TOKEN 이 비어 있어요.');

    const res = UrlFetchApp.fetch(SYNC_URL, {
      headers: { 'X-Sync-Token': token },
      muteHttpExceptions: true,
    });
    const code = res.getResponseCode();
    if (code !== 200) {
      throw new Error('체다 서버 응답 ' + code + ': ' + res.getContentText().slice(0, 200));
    }
    const data = JSON.parse(res.getContentText());
    const ss = SpreadsheetApp.getActiveSpreadsheet();

    SHEETS.forEach(({ key, name }) => {
      const sheet = ss.getSheetByName(name) || ss.insertSheet(name);
      sheet.clear();
      sheet.clearConditionalFormatRules();
      writeTable_(sheet, data[key]);
      sheet.getRange('A1').setNote('마지막 동기화: ' + data.updated_at);
    });

    colorStatus_(ss.getSheetByName('참여자 현황'), data.participants);
  } finally {
    lock.releaseLock();
  }
}

/** 매일 아침 syncWearable 이 돌도록 트리거를 (다시) 만든다. 처음 한 번만 실행. */
function setupTrigger() {
  removeTrigger();
  ScriptApp.newTrigger('syncWearable').timeBased().everyDays(1).atHour(RUN_HOUR).create();
  syncWearable();
}

/** 자동 동기화를 끄고 싶을 때 실행. */
function removeTrigger() {
  ScriptApp.getProjectTriggers()
    .filter((t) => t.getHandlerFunction() === 'syncWearable')
    .forEach((t) => ScriptApp.deleteTrigger(t));
}

/** 표를 쓰고 같은 스타일을 입힌다. 숫자는 숫자로, 나머지(날짜·시각 포함)는 글자 그대로 둔다. */
function writeTable_(sheet, rows) {
  const nRows = rows.length;
  const nCols = rows[0].length;
  const range = sheet.getRange(1, 1, nRows, nCols);
  range.setNumberFormat('@'); // 날짜를 글자 그대로
  // 글자가 = + - @ 로 시작하면 수식으로 실행되지 않게 ' 를 붙인다(서버도 거르지만 한 번 더)
  const safe = rows.map((r) =>
    r.map((v) => (typeof v === 'string' && /^[=+\-@]/.test(v) ? "'" + v : v))
  );
  range.setValues(safe);
  // 숫자 칸은 숫자 서식으로 되돌린다(정렬·합계가 되도록)
  for (let c = 0; c < nCols; c++) {
    if (rows.slice(1).some((r) => typeof r[c] === 'number')) {
      sheet.getRange(2, c + 1, Math.max(nRows - 1, 1), 1).setNumberFormat('0');
    }
  }
  range
    .setFontFamily(STYLE.font)
    .setFontSize(STYLE.size)
    .setFontColor(STYLE.color)
    .setVerticalAlignment('middle')
    .setBorder(true, true, true, true, true, true, STYLE.border, SpreadsheetApp.BorderStyle.SOLID);
  sheet
    .getRange(1, 1, 1, nCols)
    .setBackground(STYLE.headerBg)
    .setFontWeight('bold')
    .setWrap(true);
  sheet.setFrozenRows(1);
  sheet.setFrozenColumns(Math.min(2, nCols));
  sheet.autoResizeColumns(1, nCols);
}

/** '참여자 현황'의 상태 열을 조건부 서식으로 칠한다(줄 전체). */
function colorStatus_(sheet, rows) {
  if (!sheet || rows.length < 2) return;
  const col = rows[0].indexOf('상태') + 1;
  if (col < 1) return;
  const letter = String.fromCharCode(64 + col);
  const body = sheet.getRange(2, 1, rows.length - 1, rows[0].length);
  const rule = (text, bg) =>
    SpreadsheetApp.newConditionalFormatRule()
      .whenFormulaSatisfied('=$' + letter + '2="' + text + '"')
      .setBackground(bg)
      .setRanges([body])
      .build();
  sheet.setConditionalFormatRules([
    rule('확인 필요', STYLE.warnBg),
    rule('끊김', STYLE.badBg),
    rule('수면 기록 없음', STYLE.badBg),
  ]);
}
