const input = document.getElementById('inputText');
const fileInput = document.getElementById('fileInput');
const dropzone = document.getElementById('dropzone');
const err = document.getElementById('err');
const stTotal = document.getElementById('stTotal');
const stBad = document.getElementById('stBad');
const stSum = document.getElementById('stSum');
const docsBody = document.getElementById('docsBody');
const filterSupplier = document.getElementById('filterSupplier');
const filterStatus = document.getElementById('filterStatus');
const cmpLeft = document.getElementById('cmpLeft');
const cmpRight = document.getElementById('cmpRight');
const compareBtn = document.getElementById('compareBtn');
const cmpResult = document.getElementById('cmpResult');

let expandedId = null;
let cachedDocs = [];

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, (ch) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]
  ));
}

function renderDocs() {
  if (!cachedDocs.length) {
    docsBody.innerHTML = '<tr><td colspan="9" class="empty">Нет документов по текущему фильтру. Загрузите файл или вставьте текст выше.</td></tr>';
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
        <td><button type="button" class="del-btn" data-del="${doc.id}" title="Удалить">×</button></td>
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
        <td colspan="9">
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

function syncCompareSelects() {
  const prevLeft = cmpLeft.value;
  const prevRight = cmpRight.value;
  const options = cachedDocs.map((d) => `<option value="${d.id}">#${d.id} ${escapeHtml(d.supplier)} (${escapeHtml(d.invoice_number)})</option>`).join('');
  cmpLeft.innerHTML = options || '<option value="">Нет документов</option>';
  cmpRight.innerHTML = options || '<option value="">Нет документов</option>';
  if (prevLeft && cachedDocs.some((d) => String(d.id) === prevLeft)) cmpLeft.value = prevLeft;
  if (prevRight && cachedDocs.some((d) => String(d.id) === prevRight)) {
    cmpRight.value = prevRight;
  } else if (cachedDocs.length > 1) {
    cmpRight.value = String(cachedDocs[1].id);
  }
}

docsBody.addEventListener('click', async (event) => {
  const delBtn = event.target.closest('button[data-del]');
  if (delBtn) {
    const id = Number(delBtn.dataset.del);
    await fetch(`/api/documents/${id}`, { method: 'DELETE' });
    if (expandedId === id) expandedId = null;
    await loadDocs();
    return;
  }
  if (event.target.closest('a')) return;
  const row = event.target.closest('tr.doc-row');
  if (!row) return;
  const id = Number(row.dataset.id);
  expandedId = expandedId === id ? null : id;
  renderDocs();
});

async function loadDocs() {
  const params = new URLSearchParams();
  if (filterStatus.value) params.set('status', filterStatus.value);
  if (filterSupplier.value.trim()) params.set('supplier', filterSupplier.value.trim());
  const qs = params.toString() ? `?${params.toString()}` : '';
  const res = await fetch(`/api/documents${qs}`);
  const data = await res.json();
  cachedDocs = data.documents || [];
  stTotal.textContent = data.total_documents;
  stBad.textContent = data.mismatched_documents;
  stBad.classList.toggle('is-alert', Number(data.mismatched_documents) > 0);
  stSum.textContent = `${data.total_amount_rub} ₽`;
  renderDocs();
  syncCompareSelects();
}

filterStatus.addEventListener('change', loadDocs);
filterSupplier.addEventListener('input', loadDocs);

compareBtn.addEventListener('click', async () => {
  const leftId = Number(cmpLeft.value);
  const rightId = Number(cmpRight.value);
  if (!leftId || !rightId) {
    cmpResult.innerHTML = '<p class="hint">Загрузите хотя бы 2 документа для сравнения.</p>';
    return;
  }
  const res = await fetch('/api/documents/compare', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ left_doc_id: leftId, right_doc_id: rightId }),
  });
  if (!res.ok) {
    cmpResult.innerHTML = '<p class="hint">Не удалось сравнить документы.</p>';
    return;
  }
  const data = await res.json();
  const statusMap = {
    matched: '<span class="badge badge-ok">Совпадает</span>',
    mismatch: '<span class="badge badge-bad">Расхождение</span>',
    only_in_left: '<span class="badge badge-bad">Только в 1-м</span>',
    only_in_right: '<span class="badge badge-bad">Только во 2-м</span>',
  };
  const rows = data.rows.map((r) => `
    <tr>
      <td>${escapeHtml(r.name)}</td>
      <td class="num">${r.left_quantity ?? '-'} / ${r.right_quantity ?? '-'}</td>
      <td class="num">${r.left_total_rub ? `${escapeHtml(r.left_total_rub)} ₽` : '-'}</td>
      <td class="num">${r.right_total_rub ? `${escapeHtml(r.right_total_rub)} ₽` : '-'}</td>
      <td class="num">${escapeHtml(r.diff_rub)} ₽</td>
      <td>${statusMap[r.status] || escapeHtml(r.status)}</td>
    </tr>`).join('');
  const badge = data.status === 'ok'
    ? '<span class="badge badge-ok">Документы полностью совпадают</span>'
    : `<span class="badge badge-bad">Разница итогов: ${escapeHtml(data.total_diff_rub)} ₽</span>`;
  cmpResult.innerHTML = `
    <div class="cmp-summary">${badge} <span>Совпало позиций: ${data.matched_count}, расхождений: ${data.mismatched_count}</span></div>
    <div class="table-wrap">
      <table class="sub-table">
        <thead><tr><th>Позиция</th><th class="num">Кол-во (1 / 2)</th><th class="num">Док. 1</th><th class="num">Док. 2</th><th class="num">Разница</th><th>Статус</th></tr></thead>
        <tbody>${rows}</tbody>
      </table>
    </div>`;
});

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
