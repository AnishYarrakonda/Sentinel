/* A pretend Google: just enough of Sheets, locks and settings to run the real Code.gs on a computer. */
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');

process.env.TZ = 'America/Los_Angeles';
const CODE = path.join(__dirname, '..', '..', 'claude_control', 'Code.gs');

/* Like Sheets: a leading ' means text, and a leading = means a formula. */
function typed(value) {
  if (typeof value !== 'string') return { value, formula: false };
  if (value.startsWith("'")) return { value: value.slice(1), formula: false };
  return { value, formula: value.startsWith('=') };
}

class Sheet {
  constructor(name, grid) { this.name = name; this.grid = (grid || []).map(r => r.map(typed)); this.maxRows = 1000; this.maxColumns = 26; }
  cell(r, c) { return (this.grid[r - 1] || [])[c - 1] || { value: '' }; }
  getLastRow() { let n = this.grid.length; while (n && !this.grid[n - 1].some(c => c && c.value !== '')) n--; return n; }
  getLastColumn() { return Math.max(0, ...this.grid.map(r => { let n = r.length; while (n && (!r[n - 1] || r[n - 1].value === '')) n--; return n; })); }
  getMaxRows() { return this.maxRows; }
  getMaxColumns() { return this.maxColumns; }
  insertRowsAfter(_, n) { this.maxRows += n; }
  insertColumnsAfter(_, n) { this.maxColumns += n; }
  setFrozenRows() {}
  getDataRange() { return this.getRange(1, 1, Math.max(1, this.getLastRow()), Math.max(1, this.getLastColumn())); }
  getRange(row, col, rows = 1, cols = 1) {
    const sheet = this;
    if (row < 1 || col < 1 || row + rows - 1 > sheet.maxRows || col + cols - 1 > sheet.maxColumns) throw new Error('Those rows are outside the sheet.');
    const map = f => Array.from({ length: rows }, (_, r) => Array.from({ length: cols }, (_, c) => f(sheet.cell(row + r, col + c))));
    const range = {
      getValues: () => map(c => c.value),
      getDisplayValues: () => map(c => c.value instanceof Date ? 'a date' : c.formula ? '#RAN A FORMULA' : String(c.value)),
      setValues(grid) {
        grid.forEach((line, r) => line.forEach((v, c) => {
          while (sheet.grid.length < row + r) sheet.grid.push([]);
          sheet.grid[row + r - 1][col + c - 1] = typed(v);
        }));
        return range;
      },
      setValue: v => range.setValues([[v]]),
      setFontWeight: () => range,
    };
    return range;
  }
}

/** options.sheets: {name: grid}. options.noSheet: the small permission doesn't work. options.busy: someone holds the lock. */
function fakeGoogle(options = {}) {
  const sheets = new Map(Object.entries(options.sheets || {}).map(([n, g]) => [n, new Sheet(n, g)]));
  const log = { zone: 'Etc/GMT', locked: false, writesWithoutLock: 0, props: new Map(), busy: options.busy, menus: [], windows: [] };
  const book = {
    getSheetByName: n => sheets.get(n) || null,
    insertSheet: n => { sheets.set(n, new Sheet(n)); return sheets.get(n); },
    getSpreadsheetTimeZone: () => log.zone,
    setSpreadsheetTimeZone: z => { log.zone = z; },
  };
  const setValues = Sheet.prototype.getRange;
  for (const s of sheets.values()) s.getRange = setValues;
  const context = vm.createContext({
    console: { log() {} },
    SpreadsheetApp: { getActiveSpreadsheet: () => { if (options.noSheet === 'throws') throw new Error('You do not have permission'); return options.noSheet ? null : book; }, flush() {},
      getUi: () => ({
        createMenu(name) { const menu = { name, items: [], addItem(words, run) { menu.items.push([words, run]); return menu; }, addToUi() { log.menus.push(menu); } }; return menu; },
        showModalDialog(page, title) { log.windows.push({ page, title }); },
      }) },
    LockService: { getScriptLock: () => ({
      tryLock() { if (log.busy || log.locked) return false; log.locked = true; if (log.whenLocked) { const f = log.whenLocked; log.whenLocked = null; f(); } return true; },
      releaseLock() { log.locked = false; },
    }) },
    PropertiesService: { getUserProperties: () => ({ getProperty: k => log.props.has(k) ? log.props.get(k) : null, setProperty: (k, v) => { log.props.set(k, v); } }) },
    HtmlService: { createHtmlOutputFromFile: f => { const o = { file: f, tags: {}, setTitle: () => o, addMetaTag: (k, v) => { o.tags[k] = v; return o; }, setWidth: n => { o.width = n; return o; }, setHeight: n => { o.height = n; return o; } }; return o; } },
  });
  vm.runInContext(fs.readFileSync(CODE, 'utf8'), context);
  const api = {};
  for (const name of ['doGet', 'onOpen', 'openPage', 'setup', 'getState', 'sendOrder', 'takeBack', 'answerQuestion', 'moveJob', 'assignJob', 'setUsage', 'saveSettings', 'toTime_', 'pacific_']) {
    /* google.script.run only carries plain data, so the answer goes through JSON here too. */
    api[name] = (...args) => { const r = context[name](...args); return name === 'doGet' ? r : r === undefined ? undefined : JSON.parse(JSON.stringify(r)); };
  }
  const rows = name => { const s = sheets.get(name), n = s.getLastRow(); return n < 2 ? [] : s.getRange(2, 1, n - 1, s.getLastColumn()).getDisplayValues(); };
  const put = (name, row, col, value) => sheets.get(name).getRange(row, col).setValue(value);
  return { api, rows, put, log, sheets };
}
module.exports = { fakeGoogle };
