/**
 * 체다 → 구글시트 '체다 사용자 데이터' 자동 동기화 (Google Apps Script)
 *
 * 설치 (시트에서 한 번만):
 *  1) 시트 메뉴 [확장 프로그램] → [Apps Script] → 이 파일 내용을 통째로 붙여넣고 저장
 *  2) 왼쪽 톱니바퀴 [프로젝트 설정] → 맨 아래 [스크립트 속성] → 속성 추가
 *       SYNC_TOKEN = (서버 .env 의 SHEET_SYNC_TOKEN 값)
 *  3) 위쪽 함수 선택에서 setupTrigger 고르고 [실행] → 권한 허용
 *     → 바로 한 번 동기화하고, 그 뒤로 10분마다 자동 실행
 *
 * 동작:
 *  - '참여율' 시트: A~C열(아이디·닉네임·XP)만 덮어쓴다. D열부터 적어 둔 메모는 건드리지 않는다
 *    (단, 순서가 XP 순으로 바뀌므로 줄 옆 메모는 다른 회원 옆으로 밀릴 수 있다).
 *  - '건강 데이터' 시트: 전체를 지우고 다시 쓴다. (회원당 한 줄 — 수면은 가장 최근 밤만)
 *  - '수면 기록' 시트: 전체를 지우고 다시 쓴다. (하룻밤 = 한 줄, 지난 밤 전부. 없으면 자동으로 만든다)
 *  - '시트4'(수면 30초 판정): 한 사람의 하룻밤 = 한 줄. 밤 9시~오전 11시를 30초 칸(1,680칸)으로 나눠
 *    그 순간의 판정을 한 글자로 가로로 적고 색을 칠한다(켜=화면 켜짐 회색, 깸 노랑, 얕 하늘, 깊 파랑, 렘 보라).
 *    줄은 아이디 → 날짜 순. 매번 다시 쓰지 않고 새로 생기거나 바뀐 밤만 지우고 다시 받는다.
 *    어떤 밤이 들어 있는지는 숨긴 시트 '_시트4_목록'에 적어 둔다(지우지 마세요).
 *    시트 이름을 바꿔도 시트 번호로 찾는다. 시트 전체가 900만 칸에 가까워지면 더 넣지 않는다.
 *  - '수면확인' 시트: 회원이 아침 확인 질문에 답한 밤만 — 고침(시각을 고침) / 맞음(앱 값이 맞다고 함).
 *    앱이 잰 값과 회원 기준 값, 차이(분, 회원 − 앱)를 나란히 적는다. 매번 전체를 지우고 다시 쓴다.
 *    시트 번호로 찾고, 없으면 이름으로, 그래도 없으면 만든다.
 *  - 위 시트들(시트4 제외)은 매번 예전 서식을 지우고 같은 글꼴·크기·색·테두리로 다시 칠한다.
 *  - 각 시트 A1 셀 메모에 마지막 동기화 시각을 남긴다.
 */

const SYNC_URL = 'https://api.cheddar-care.com/api/sheet-sync';
const PARTICIPATION_SHEET = '참여율';
const HEALTH_SHEET = '건강 데이터';
const SLEEP_LOG_SHEET = '수면 기록';
const SLEEP_CHECK_SHEET = '수면확인';
const SLEEP_CHECK_SHEET_ID = 4914249; // 이름을 바꿔도 찾도록
const INTERVAL_MINUTES = 10;

function syncCheddar() {
  const startedAt = Date.now();
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(30 * 1000)) return; // 이전 실행이 아직 도는 중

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

    // 1) 참여율 — A~C열만 (D열부터 적어 둔 메모는 그대로)
    const p = getOrCreateSheet_(ss, PARTICIPATION_SHEET);
    const pRows = data.participation;
    const pLast = Math.max(p.getLastRow(), pRows.length);
    p.getRange(1, 1, pLast, 3).clear(); // 값 + 예전 서식까지 지움
    writeTable_(p, pRows);
    p.getRange('A1').setNote('마지막 동기화: ' + data.updated_at);

    // 2) 건강 데이터 — 시트 전체
    const h = getOrCreateSheet_(ss, HEALTH_SHEET);
    h.clear(); // 값 + 예전 서식까지 지움
    writeTable_(h, data.health);
    h.getRange('A1').setNote('마지막 동기화: ' + data.updated_at);

    // 3) 수면 기록 — 하룻밤 = 한 줄, 지난 밤 전부 (서버가 아직 예전 버전이면 건너뜀)
    if (data.sleep_log) {
      const s = getOrCreateSheet_(ss, SLEEP_LOG_SHEET);
      s.clear();
      writeTable_(s, data.sleep_log);
      s.getRange('A1').setNote('마지막 동기화: ' + data.updated_at);
    }

    // 4) 수면확인 — 회원이 고치거나 "맞아요"라고 한 밤만 (서버가 아직 예전 버전이면 건너뜀)
    if (data.sleep_check) {
      const c =
        ss.getSheets().filter((sh) => sh.getSheetId() === SLEEP_CHECK_SHEET_ID)[0] ||
        getOrCreateSheet_(ss, SLEEP_CHECK_SHEET);
      c.clear();
      writeTable_(c, data.sleep_check);
      c.getRange('A1').setNote(
        '마지막 동기화: ' + data.updated_at +
          '\n고침 = 회원이 시각을 고친 밤, 맞음 = 앱이 잰 시각이 맞다고 한 밤' +
          '\n차이(분) = 회원 기준 − 앱이 잰 값 (+면 회원 쪽이 늦거나 김)' +
          (data.sleep_check.length === 1 ? '\n아직 답한 회원이 없어요.' : '')
      );
    }

    // 5) 시트4 — 수면 30초 기록 (누적, 바뀐 밤만)
    syncSleepRaw_(ss, token, startedAt, data.updated_at);
  } finally {
    lock.releaseLock();
  }
}

/** 10분마다 syncCheddar 가 돌도록 트리거를 (다시) 만든다. 처음 한 번만 실행. */
function setupTrigger() {
  ScriptApp.getProjectTriggers()
    .filter((t) => t.getHandlerFunction() === 'syncCheddar')
    .forEach((t) => ScriptApp.deleteTrigger(t));
  ScriptApp.newTrigger('syncCheddar').timeBased().everyMinutes(INTERVAL_MINUTES).create();
  syncCheddar();
}

/** 자동 동기화를 끄고 싶을 때 실행. */
function removeTrigger() {
  ScriptApp.getProjectTriggers()
    .filter((t) => t.getHandlerFunction() === 'syncCheddar')
    .forEach((t) => ScriptApp.deleteTrigger(t));
}

// ---- 표 스타일 (두 시트 공통) -------------------------------------------------
const STYLE = {
  font: 'Arial',
  size: 10,
  color: '#202124',
  headerBg: '#f1f3f4',
  border: '#dadce0',
  // 머리글 색 — 걸음/수면 열을 한눈에 구분 (관리자 화면의 걸음 청록·수면 남보라와 같은 계열)
  stepsHeaderBg: '#d9f2ee',
  stepsHeaderColor: '#0f766e',
  sleepHeaderBg: '#e4e3fb',
  sleepHeaderColor: '#4338ca',
};

/** 머리글 이름으로 걸음/수면 열을 가른다. 둘 다 아니면 공통 열(회색). */
function headerKind_(name) {
  if (/걸음/.test(name)) return 'steps';
  if (/수면|잠든|일어난/.test(name)) return 'sleep';
  return 'common';
}

/** 표를 쓰고 같은 스타일을 입힌다. 숫자는 숫자로, 나머지(날짜·시각 포함)는 글자 그대로 둔다. */
function writeTable_(sheet, rows) {
  const nRows = rows.length;
  const nCols = rows[0].length;
  const range = sheet.getRange(1, 1, nRows, nCols);

  // 날짜·시각 문자열을 시트가 멋대로 날짜로 바꿔 모양이 들쭉날쭉해지지 않게 '텍스트'로 고정
  range.setNumberFormats(
    rows.map((r) =>
      r.map((v) => (typeof v !== 'number' ? '@' : Number.isInteger(v) ? '#,##0' : '#,##0.0'))
    )
  );
  range.setValues(rows);

  range
    .setFontFamily(STYLE.font)
    .setFontSize(STYLE.size)
    .setFontColor(STYLE.color)
    .setFontWeight('normal')
    .setFontStyle('normal')
    .setBackground(null)
    .setHorizontalAlignment('center')
    .setVerticalAlignment('middle')
    .setWrap(false)
    .setBorder(true, true, true, true, true, true, STYLE.border, SpreadsheetApp.BorderStyle.SOLID);

  const header = sheet.getRange(1, 1, 1, nCols);
  header.setFontWeight('bold').setWrap(true);
  const kinds = rows[0].map((name) => headerKind_(String(name)));
  header.setBackgrounds([
    kinds.map((k) =>
      k === 'steps' ? STYLE.stepsHeaderBg : k === 'sleep' ? STYLE.sleepHeaderBg : STYLE.headerBg
    ),
  ]);
  header.setFontColors([
    kinds.map((k) =>
      k === 'steps' ? STYLE.stepsHeaderColor : k === 'sleep' ? STYLE.sleepHeaderColor : STYLE.color
    ),
  ]);
  sheet.setFrozenRows(1);
  sheet.autoResizeColumns(1, nCols);
}

function getOrCreateSheet_(ss, name) {
  return ss.getSheetByName(name) || ss.insertSheet(name);
}

// ---- 시트4: 수면 30초 판정 (하룻밤 = 한 줄, 가로) ---------------------------------------
const RAW_SHEET_ID = 77991091; // '시트4' — 이름을 바꿔도 찾도록 시트 번호로 찾는다
const RAW_INDEX_SHEET = '_시트4_목록'; // 숨김 — 시트4 에 들어간 밤(아이디|날짜)과 버전
const RAW_LEAD = 2; // 아이디·날짜 열
const RAW_BATCH = 40; // 한 번에 받아 오는 밤 수 (서버 한도와 같음)
const RAW_TIME_BUDGET_MS = 4 * 60 * 1000; // Apps Script 한 번 실행 한도(6분) 안에서 멈춘다
const MAX_CELLS = 9000000; // 구글 시트 한도 1,000만 칸 — 넘으면 다른 시트 동기화까지 멈추므로 여유를 둔다
const PHASE_COLORS = [
  ['켜', '#dadce0', '#5f6368'], // 화면 켜짐(안 잼)
  ['깸', '#fde68a', '#92400e'],
  ['얕', '#bfdbfe', '#1e40af'],
  ['깊', '#1e3a8a', '#ffffff'],
  ['렘', '#c4b5fd', '#4c1d95'],
];

function syncSleepRaw_(ss, token, startedAt, updatedAt) {
  const sheet = ss.getSheets().filter((s) => s.getSheetId() === RAW_SHEET_ID)[0];
  if (!sheet) return; // 시트4 를 지웠으면 건너뜀

  const list = fetchJson_(SYNC_URL + '/sleep-raw', token);
  const nCols = list.header.length;
  const want = {};
  list.nights.forEach((n) => (want[n.key] = n));

  const index = readIndex_(ss);
  // 처음이거나 모양이 바뀌었으면(예전 세로 기록 등) 시트를 새로 꾸민다
  const head = sheet.getLastRow() > 0 ? sheet.getRange(1, 1, 1, 3).getDisplayValues()[0] : [];
  if (head.join('|') !== list.header.slice(0, 3).join('|') || sheet.getMaxColumns() !== nCols) {
    prepareRawSheet_(sheet, list.header);
    index.map = {};
  }

  // 지울 밤: 목록에서 빠졌거나(탈퇴·아이디 변경) 버전이 바뀐 밤 + 이번에 받을 밤(중간에 끊겨 남은 줄 정리)
  const drop = {};
  Object.keys(index.map).forEach((key) => {
    if (!want[key] || want[key].ver !== index.map[key]) drop[key] = true;
  });
  const todo = list.nights.filter((n) => drop[n.key] || !index.map[n.key]);
  todo.forEach((n) => (drop[n.key] = true));
  if (Object.keys(drop).length) {
    deleteRawRows_(sheet, nCols, (key) => drop[key] || !want[key]);
    Object.keys(drop).forEach((key) => delete index.map[key]);
    writeIndex_(index);
  }

  let note = '';
  for (let i = 0; i < todo.length; i += RAW_BATCH) {
    if (Date.now() - startedAt > RAW_TIME_BUDGET_MS) {
      note = '\n남은 ' + (todo.length - i) + '밤은 다음 동기화 때 넣어요.';
      break;
    }
    if (totalCells_(ss) > MAX_CELLS) {
      note = '\n⚠️ 시트 전체 칸 수가 한도(1,000만)에 가까워 새 기록을 더 넣지 않았어요.';
      break;
    }
    const got = fetchJson_(SYNC_URL + '/sleep-raw', token, {
      nights: todo.slice(i, i + RAW_BATCH).map((n) => ({ uid: n.uid, day: n.day })),
    });
    let rows = [];
    got.nights.forEach((n) => (rows = rows.concat(n.rows)));
    appendRawRows_(sheet, nCols, rows);
    got.nights.forEach((n) => (index.map[n.key] = n.ver));
    writeIndex_(index);
  }
  if (todo.length || Object.keys(drop).length) tidyRawSheet_(sheet, nCols);
  sheet
    .getRange('A1')
    .setNote(
      '마지막 동기화: ' + updatedAt +
        '\n한 줄 = 한 사람의 하룻밤, 칸 = 30초(머리글 시각)' +
        '\n켜=화면 켜짐(안 잼) · 깸 · 얕=얕은 잠 · 깊=깊은 잠 · 렘' + note
    );
}

/** 서버 호출. body 가 있으면 POST(JSON). */
function fetchJson_(url, token, body) {
  const options = { headers: { 'X-Sync-Token': token }, muteHttpExceptions: true };
  if (body) {
    options.method = 'post';
    options.contentType = 'application/json';
    options.payload = JSON.stringify(body);
  }
  const res = UrlFetchApp.fetch(url, options);
  if (res.getResponseCode() !== 200) {
    throw new Error('체다 서버 응답 ' + res.getResponseCode() + ': ' + res.getContentText().slice(0, 200));
  }
  return JSON.parse(res.getContentText());
}

/** 처음 한 번(또는 모양이 바뀌었을 때): 시트를 비우고 머리글·칸 너비·색 규칙을 꾸민다. */
function prepareRawSheet_(sheet, header) {
  const n = header.length;
  const filter = sheet.getFilter();
  if (filter) filter.remove();
  sheet.setFrozenRows(0);
  sheet.setFrozenColumns(0);
  sheet.clear();
  sheet.setConditionalFormatRules([]);
  if (sheet.getMaxRows() > 2) sheet.deleteRows(3, sheet.getMaxRows() - 2);
  if (sheet.getMaxColumns() > n) sheet.deleteColumns(n + 1, sheet.getMaxColumns() - n);
  if (sheet.getMaxColumns() < n) sheet.insertColumnsAfter(sheet.getMaxColumns(), n - sheet.getMaxColumns());

  const head = sheet.getRange(1, 1, 1, n);
  head.setNumberFormat('@').setValues([header]);
  head
    .setFontFamily(STYLE.font)
    .setFontSize(8)
    .setFontWeight('bold')
    .setFontColor(STYLE.sleepHeaderColor)
    .setBackground(STYLE.sleepHeaderBg)
    .setHorizontalAlignment('center')
    .setVerticalAlignment('bottom');
  // 시각 머리글은 세로로 세워 칸을 좁게 둔다
  sheet.getRange(1, RAW_LEAD + 1, 1, n - RAW_LEAD).setTextRotation(90);
  sheet.getRange(1, 1, 1, RAW_LEAD).setFontSize(STYLE.size).setVerticalAlignment('middle');
  sheet.setRowHeight(1, 64);
  sheet.setColumnWidth(1, 120);
  sheet.setColumnWidth(2, 90);
  sheet.setColumnWidths(RAW_LEAD + 1, n - RAW_LEAD, 22);
  sheet.setFrozenRows(1);
  sheet.setFrozenColumns(RAW_LEAD);
}

/** 맨 아래에 줄을 붙인다. */
function appendRawRows_(sheet, nCols, rows) {
  if (!rows.length) return;
  const start = sheet.getLastRow() + 1;
  const lack = start + rows.length - 1 - sheet.getMaxRows();
  if (lack > 0) sheet.insertRowsAfter(sheet.getMaxRows(), lack);
  const range = sheet.getRange(start, 1, rows.length, nCols);
  range.setNumberFormat('@');
  range.setValues(rows);
}

/** shouldDelete(아이디|날짜) 가 참인 줄을 지운다. 이어진 묶음마다 아래부터 지운다. */
function deleteRawRows_(sheet, nCols, shouldDelete) {
  const last = sheet.getLastRow();
  if (last < 2) return;
  const keys = sheet.getRange(2, 1, last - 1, 2).getDisplayValues();
  const runs = [];
  let runStart = -1;
  for (let i = 0; i <= keys.length; i++) {
    const hit = i < keys.length && shouldDelete(keys[i][0] + '|' + keys[i][1]);
    if (hit && runStart < 0) runStart = i;
    if (!hit && runStart >= 0) {
      runs.push([runStart + 2, i - runStart]);
      runStart = -1;
    }
  }
  for (let j = runs.length - 1; j >= 0; j--) {
    // 맨 아래 줄까지 지우면 시트에 줄이 하나도 안 남을 수 있어 한 줄은 남긴다
    if (runs[j][0] + runs[j][1] - 1 >= sheet.getMaxRows() && runs[j][0] === 2) {
      sheet.getRange(2, 1, runs[j][1], nCols).clearContent();
      if (runs[j][1] > 1) sheet.deleteRows(3, runs[j][1] - 1);
    } else {
      sheet.deleteRows(runs[j][0], runs[j][1]);
    }
  }
}

/** 아이디 → 날짜 순으로 정렬하고, 필터·색 규칙을 늘어난 줄까지 다시 잡는다.
 *  누군가 골라 둔 필터 조건(예: 아이디)은 그대로 둔다. */
function tidyRawSheet_(sheet, nCols) {
  const old = sheet.getFilter();
  const criteria = [];
  if (old) {
    for (let c = 1; c <= RAW_LEAD; c++) criteria[c] = old.getColumnFilterCriteria(c);
    old.remove();
  }
  const last = Math.max(sheet.getLastRow(), 2);
  if (sheet.getLastRow() > 2) {
    sheet.getRange(2, 1, last - 1, nCols).sort([
      { column: 1, ascending: true },
      { column: 2, ascending: true },
    ]);
  }
  const filter = sheet.getRange(1, 1, last, RAW_LEAD).createFilter();
  for (let c = 1; c <= RAW_LEAD; c++) if (criteria[c]) filter.setColumnFilterCriteria(c, criteria[c]);

  const body = sheet.getRange(2, RAW_LEAD + 1, last - 1, nCols - RAW_LEAD);
  body.setFontSize(7).setHorizontalAlignment('center');
  sheet.setConditionalFormatRules(
    PHASE_COLORS.map((p) =>
      SpreadsheetApp.newConditionalFormatRule()
        .whenTextEqualTo(p[0])
        .setBackground(p[1])
        .setFontColor(p[2])
        .setRanges([body])
        .build()
    )
  );
}

function readIndex_(ss) {
  let sheet = ss.getSheetByName(RAW_INDEX_SHEET);
  if (!sheet) {
    sheet = ss.insertSheet(RAW_INDEX_SHEET);
    sheet.hideSheet();
  }
  const map = {};
  const last = sheet.getLastRow();
  if (last > 0) {
    sheet.getRange(1, 1, last, 2).getDisplayValues().forEach((r) => {
      if (r[0]) map[r[0]] = r[1];
    });
  }
  return { sheet: sheet, map: map };
}

function writeIndex_(index) {
  const rows = Object.keys(index.map).map((k) => [k, index.map[k]]);
  index.sheet.clearContents();
  if (!rows.length) return;
  if (index.sheet.getMaxRows() < rows.length) {
    index.sheet.insertRowsAfter(index.sheet.getMaxRows(), rows.length - index.sheet.getMaxRows());
  }
  const range = index.sheet.getRange(1, 1, rows.length, 2);
  range.setNumberFormat('@');
  range.setValues(rows);
}

function totalCells_(ss) {
  return ss.getSheets().reduce((sum, s) => sum + s.getMaxRows() * s.getMaxColumns(), 0);
}
