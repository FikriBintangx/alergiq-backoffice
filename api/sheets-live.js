// Vercel Serverless API: GET /api/sheets-live
// Pulls live real-time data from all 7 tabs of the AlergiQ Google Sheet (no caching).
const SPREADSHEET_ID =
  process.env.ALERG_SHEET_ID || '1N23TQyJFGvwqf0WLE_Nwf0Xw2KGg9F9lveWksO1vGo4';

const TABS = [
  { id: '1_Penyakit_Kulit_Alergi', label: 'Penyakit Kulit & Alergi' },
  { id: '2_Indikator_Gejala', label: 'Indikator Gejala' },
  { id: '3_Makanan_Pemicu', label: 'Makanan Pemicu' },
  { id: '4_Skincare_INCI', label: 'Skincare INCI' },
  { id: '5_Rules_Forward_Chaining', label: 'Rules Forward Chaining' },
  { id: '6_Red_Flags_Darurat', label: 'Red Flags Darurat' },
  { id: '7_Visual_Patterns', label: 'Visual Patterns' },
];

function parseCsvRows(text) {
  const rows = [];
  let row = [];
  let cell = '';
  let inQuotes = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (inQuotes) {
      if (ch === '"' && text[i + 1] === '"') {
        cell += '"';
        i++;
      } else if (ch === '"') {
        inQuotes = false;
      } else {
        cell += ch;
      }
    } else if (ch === '"') {
      inQuotes = true;
    } else if (ch === ',') {
      row.push(cell);
      cell = '';
    } else if (ch === '\n') {
      row.push(cell.replace(/\r$/, ''));
      if (row.some((v) => v.trim() !== '')) rows.push(row);
      row = [];
      cell = '';
    } else {
      cell += ch;
    }
  }
  if (cell.length || row.length) {
    row.push(cell.replace(/\r$/, ''));
    if (row.some((v) => v.trim() !== '')) rows.push(row);
  }
  if (!rows.length) return { headers: [], rows: [] };
  const rawHeaders = rows[0].map((h) => h.trim());
  while (rawHeaders.length && !rawHeaders[rawHeaders.length - 1]) {
    rawHeaders.pop();
  }
  const headers = rawHeaders;
  const dataRows = rows.slice(1).map((r) =>
    headers.map((_, idx) => (r[idx] ?? '').trim())
  );
  return { headers, rows: dataRows };
}

async function fetchLiveTab(tabId) {
  const url = `https://docs.google.com/spreadsheets/d/${SPREADSHEET_ID}/gviz/tq?tqx=out:csv&sheet=${encodeURIComponent(tabId)}&_cb=${Date.now()}`;
  const resp = await fetch(url, { cache: 'no-store' });
  if (!resp.ok) {
    throw new Error(`Sheet ${tabId} HTTP ${resp.status}`);
  }
  const csv = await resp.text();
  return parseCsvRows(csv);
}

module.exports = async function handler(req, res) {
  res.setHeader('Access-Control-Allow-Origin', '*');
  res.setHeader('Access-Control-Allow-Methods', 'GET, OPTIONS');
  res.setHeader('Cache-Control', 'no-store, no-cache, must-revalidate, max-age=0');
  res.setHeader('Pragma', 'no-cache');
  if (req.method === 'OPTIONS') return res.status(200).end();

  try {
    const settled = await Promise.all(
      TABS.map(async (t) => [t.id, await fetchLiveTab(t.id)])
    );
    const sheets = Object.fromEntries(settled);
    const counts = {};
    for (const t of TABS) {
      counts[t.id] = (sheets[t.id]?.rows || []).length;
    }
    return res.status(200).json({
      meta: {
        source: 'google_sheets_live',
        spreadsheet_id: SPREADSHEET_ID,
        spreadsheet_url: `https://docs.google.com/spreadsheets/d/${SPREADSHEET_ID}`,
        synced_at: new Date().toISOString(),
        tabs: TABS,
        counts,
      },
      sheets,
    });
  } catch (err) {
    return res.status(502).json({
      error: 'Gagal sync live dari Google Sheets.',
      detail: String(err),
    });
  }
};
