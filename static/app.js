const input = document.getElementById('inputText');
const fileInput = document.getElementById('fileInput');
const dropzone = document.getElementById('dropzone');
const err = document.getElementById('err');
const stTotal = document.getElementById('stTotal');
const stBad = document.getElementById('stBad');
const stSum = document.getElementById('stSum');
const docsBody = document.getElementById('docsBody');

let expandedId = null;
let cachedDocs = [];

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, (ch) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]
  ));
}

function renderDocs() {
  if (!cachedDocs.length) {
    docsBody.innerHTML = '<tr><td colspan="8" class="empty">Пока нет проверенных документов. Загрузите файл или вставьте текст выше.</td></tr>';
    return;
  }

  docsBody.innerHTML = cachedDocs.map((doc) => {
    const isOpen = expandedId === doc.id;
    const badge = doc.status === 'ok'
      ? '<span class="badge badge-ok">Совпадает</span>'
      : `<span class="badge badge-bad">Расхождение ${escapeHtml(doc.diff_rub)} ₽</span>`;

    const mainRow = `
      <tr class="doc-row${isOpen ? ' is-open' : ''}" data-id="${doc.id}" aria-expanded="${isOpen}">
        <td class="chev-cell"><span class="chev">▸</span></td>
        <td>#${doc.id}</td>
        <td>${escapeHtml(doc.supplier)}</td>
        <td>${escapeHtml(doc.invoice_number)}</td>
        <td class="num">${escapeHtml(doc.calculated_total_rub)} ₽</td>
        <td class="num">${doc.declared_total_rub ? `${escapeHtml(doc.declared_total_rub)} ₽` : '-'}</td>
        <td>${badge}</td>
        <td><a class="dl" href="/api/documents/${doc.id}/export.xlsx">.xlsx</a></td>
      </tr>`;

    if (!isOpen) return mainRow;

    const itemRows = (doc.items || []).map((item, idx) => `
      <tr>
        <td>${idx + 1}</td>
        <td>${escapeHtml(item.name)}</td>
        <td class="num">${item.quantity}</td>
        <td class="num">${escapeHtml(item.unit_price_rub)} ₽</td>
        <td class="num">${escapeHtml(item.line_total_rub)} ₽</td>
      </tr>`).join('');

    return `${mainRow}
      <tr class="details-row">
        <td colspan="8">
          <table class="sub-table">
            <thead>
              <tr><th>№</th><th>Позиция</th><th class="num">Кол-во</th><th class="num">Цена</th><th class="num">Сумма</th></tr>
            </thead>
            <tbody>${itemRows}</tbody>
          </table>
        </td>
      </tr>`;
  }).join('');
}

docsBody.addEventListener('click', (event) => {
  if (event.target.closest('a')) return;
  const row = event.target.closest('tr.doc-row');
  if (!row) return;
  const id = Number(row.dataset.id);
  expandedId = expandedId === id ? null : id;
  renderDocs();
});

async function loadDocs() {
  const res = await fetch('/api/documents');
  const data = await res.json();
  cachedDocs = data.documents || [];
  stTotal.textContent = data.total_documents;
  stBad.textContent = data.mismatched_documents;
  stBad.classList.toggle('is-alert', Number(data.mismatched_documents) > 0);
  stSum.textContent = `${data.total_amount_rub} ₽`;
  renderDocs();
}

async function uploadFile(file) {
  if (!file) return;
  err.textContent = '';
  const form = new FormData();
  form.append('file', file);

  const res = await fetch('/api/documents/upload', { method: 'POST', body: form });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    err.textContent = body.detail || 'Не удалось обработать файл';
    return;
  }
  const created = await res.json();
  expandedId = created.id;
  await loadDocs();
}

document.getElementById('parseBtn').addEventListener('click', async () => {
  err.textContent = '';
  const res = await fetch('/api/documents/parse', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text: input.value, source_name: 'web_ui' }),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    err.textContent = body.detail || 'Не удалось разобрать документ';
    return;
  }
  const created = await res.json();
  expandedId = created.id;
  await loadDocs();
});

document.getElementById('sampleOkBtn').addEventListener('click', () => {
  input.value = 'Поставщик: ООО Логистика-Центр\nСчёт № 418-26\n1. Доставка груза Москва-Воронеж | 2 | 4500.50\n2. Упаковка паллет | 3 | 350.00\nИтого: 10051.00';
});

document.getElementById('sampleBadBtn').addEventListener('click', () => {
  input.value = 'Поставщик: ИП Смирнов А.В.\nНакладная № 92\n1. Короб 600x400x400 | 100 | 64.33\n2. Стрейч-плёнка 23 мкм | 5 | 410.00\nИтого: 8482.99';
});

fileInput.addEventListener('change', () => {
  const file = fileInput.files?.[0];
  uploadFile(file);
  fileInput.value = '';
});

dropzone.addEventListener('dragover', (event) => {
  event.preventDefault();
  dropzone.classList.add('is-dragover');
});

dropzone.addEventListener('dragleave', () => {
  dropzone.classList.remove('is-dragover');
});

dropzone.addEventListener('drop', (event) => {
  event.preventDefault();
  dropzone.classList.remove('is-dragover');
  const file = event.dataTransfer?.files?.[0];
  uploadFile(file);
});

loadDocs();
