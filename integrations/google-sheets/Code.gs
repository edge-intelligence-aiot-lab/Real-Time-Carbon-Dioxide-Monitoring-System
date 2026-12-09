// Bound to the user's manually created Google Sheet. Deploy as owner.
const TAB_NAME = 'Raw readings';
const HEADERS = [
  'Source', 'Record ID', 'Received UTC', 'Received UTC+08:00',
  'Inlet CO2 (ppm)', 'Outlet CO2 (ppm)', 'Inlet temperature (C)', 'Outlet temperature (C)',
  'Inlet humidity (%RH)', 'Outlet humidity (%RH)', 'Inlet PM2.5 (ug/m3)', 'Outlet PM2.5 (ug/m3)',
  'Mass estimated (g)', 'Apparent CO2 reduction (%)', 'Measurement note'
];

function setupLogger() {
  const book = SpreadsheetApp.getActiveSpreadsheet();
  if (!book) throw new Error('Open this script through Extensions > Apps Script in your Sheet.');
  PropertiesService.getScriptProperties().setProperty('SPREADSHEET_ID', book.getId());
  let sheet = book.getSheetByName(TAB_NAME);
  if (!sheet) sheet = book.insertSheet(TAB_NAME);
  if (sheet.getLastRow() === 0) {
    sheet.getRange(1, 1, 1, HEADERS.length).setValues([HEADERS]);
    sheet.getRange(1, 1, 1, HEADERS.length).setFontWeight('bold').setBackground('#e8eef3');
    sheet.setFrozenRows(1);
    sheet.getRange('C:D').setNumberFormat('@');
    sheet.getRange('E:F').setNumberFormat('0');
    sheet.getRange('G:J').setNumberFormat('0.00');
    sheet.getRange('K:L').setNumberFormat('0');
    sheet.getRange('M:N').setNumberFormat('0.00');
    sheet.setColumnWidths(1, HEADERS.length, 165);
    sheet.setColumnWidths(3, 2, 230);
    sheet.setColumnWidth(15, 285);
  }
  Logger.log('Logger sheet prepared. Configure SYNC_TOKEN in Script Properties; do not share it.');
}

function reply(data) {
  return ContentService.createTextOutput(JSON.stringify(data)).setMimeType(ContentService.MimeType.JSON);
}

function doGet() {
  return reply({ok:false, error:'Use authenticated POST. No readings are exposed here.'});
}

function processRequest(data, sheet, props) {
  if (!/^[A-Za-z0-9_-]{1,64}$/.test(data.source || '')) throw new Error('Invalid source');
  const source = props.getProperty('SOURCE_ID');
  if (source && source !== data.source) throw new Error('This log belongs to a different database source');
  const headers = sheet.getRange(1,1,1,HEADERS.length).getValues()[0];
  if (JSON.stringify(headers) !== JSON.stringify(HEADERS)) throw new Error('Run setupLogger; preserve raw headers');
  const end = sheet.getLastRow();
  let last = end > 1 ? sheet.getRange(end,2).getValue() : 0;
  if (!Number.isSafeInteger(last) || last < 0) throw new Error('Invalid final record ID; raw sheet was edited');
  if (!source) props.setProperty('SOURCE_ID',data.source);
  if (data.action === 'status') return {ok:true,last_id:last};
  if (data.action !== 'append' || !Array.isArray(data.rows) || data.rows.length > 100) throw new Error('Invalid batch');
  let previous = 0;
  const fresh = [];
  for (const row of data.rows) {
    if (!Array.isArray(row) || row.length !== HEADERS.length || row[0] !== data.source ||
        !Number.isSafeInteger(row[1]) || row[1] <= previous) throw new Error('Invalid record order');
    previous = row[1];
    if (!/^\d{4}-\d{2}-\d{2}T.*\+00:00$/.test(row[2]) ||
        !/^\d{4}-\d{2}-\d{2}T.*\+08:00$/.test(row[3])) throw new Error('Invalid receipt time');
    for (let c=4;c<=12;c++) {
      if (row[c] !== '' && (typeof row[c] !== 'number' || !Number.isFinite(row[c]))) throw new Error('Invalid numeric cell');
    }
    if (row[13] !== '' || row[14] !== 'Mass estimated; see calibration log') throw new Error('Invalid annotation');
    if (row[1] > last) fresh.push(row.slice());
  }
  if (fresh.length) {
    for (let i=0;i<fresh.length;i++) {
      const r=end+1+i;
      // Percentage points, not a percent-formatted fractional cell. Blank for missing/zero inlet.
      fresh[i][13] = '=IF(OR(E'+r+'="",F'+r+'="",E'+r+'<=0),"",(E'+r+'-F'+r+')/E'+r+'*100)';
    }
    sheet.getRange(end+1,1,fresh.length,HEADERS.length).setValues(fresh);
    SpreadsheetApp.flush();
    last = fresh[fresh.length-1][1];
  }
  // The last persisted sheet row is the checkpoint. Retries skip committed IDs.
  return {ok:true,last_id:last,appended:fresh.length};
}

function doPost(e) {
  const props = PropertiesService.getScriptProperties();
  const secret = props.getProperty('SYNC_TOKEN');
  let data;
  try {
    if (!e || !e.postData || e.postData.contents.length > 250000) return reply({ok:false,error:'Invalid request'});
    data = JSON.parse(e.postData.contents);
  } catch (_) { return reply({ok:false,error:'Invalid JSON'}); }
  if (!secret || secret.length < 32 || data.token !== secret) return reply({ok:false,error:'Unauthorized'});
  const lock=LockService.getScriptLock();
  if (!lock.tryLock(20000)) return reply({ok:false,error:'Busy; retry later'});
  try {
    const id=props.getProperty('SPREADSHEET_ID');
    if (!id) throw new Error('Run setupLogger first');
    const sheet=SpreadsheetApp.openById(id).getSheetByName(TAB_NAME);
    if (!sheet) throw new Error('Raw readings tab missing');
    return reply(processRequest(data,sheet,props));
  } catch (_) { return reply({ok:false,error:'Log configuration or record validation failed'}); }
  finally { lock.releaseLock(); }
}
