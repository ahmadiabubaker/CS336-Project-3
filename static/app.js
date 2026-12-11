const form = document.querySelector('#query-form');
const question = document.querySelector('#question');
const askButton = document.querySelector('#ask-button');
const newQuestionButton = document.querySelector('#new-question');
const output = document.querySelector('#output');
const message = document.querySelector('#message');
const table = document.querySelector('#result-table');
const filter = document.querySelector('#filter');
const debugToggle = document.querySelector('#debug-toggle');
let data = null;
let sortColumn = -1;
let sortDirection = 1;
let isSubmitting = false;

function setMessage(text, loading = false) {
  message.textContent = text;
  message.classList.toggle('loading', loading);
}

function displayTable(restoreSortFocus = -1) {
  if (!data) return;
  const thead = table.querySelector('thead');
  const tbody = table.querySelector('tbody');
  thead.replaceChildren();
  tbody.replaceChildren();
  const header = document.createElement('tr');
  data.columns.forEach((column, index) => {
    const th = document.createElement('th');
    th.textContent = column + (sortColumn === index ? (sortDirection > 0 ? ' ↑' : ' ↓') : ' ↕');
    th.tabIndex = 0;
    if (sortColumn === index) th.setAttribute('aria-sort', sortDirection > 0 ? 'ascending' : 'descending');
    th.addEventListener('click', () => { sortDirection = sortColumn === index ? -sortDirection : 1; sortColumn = index; displayTable(index); });
    th.addEventListener('keydown', event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); th.click(); } });
    header.appendChild(th);
  });
  thead.appendChild(header);
  if (restoreSortFocus >= 0) thead.querySelectorAll('th')[restoreSortFocus]?.focus({preventScroll: true});
  const needle = filter.value.trim().toLowerCase();
  const rows = data.rows.filter(row => row.some(value => String(value).toLowerCase().includes(needle)));
  if (sortColumn >= 0) rows.sort((a, b) => {
    const left = a[sortColumn], right = b[sortColumn];
    const aNum = Number(left), bNum = Number(right);
    const comparison = left !== '' && right !== '' && Number.isFinite(aNum) && Number.isFinite(bNum)
      ? aNum - bNum : String(left).localeCompare(String(right), undefined, {numeric: true});
    return comparison * sortDirection;
  });
  rows.forEach(row => {
    const tr = document.createElement('tr');
    row.forEach(value => { const td = document.createElement('td'); td.textContent = value === '' ? '—' : value; tr.appendChild(td); });
    tbody.appendChild(tr);
  });
  document.querySelector('#row-count').textContent = data.truncated
    ? `${rows.length} visible of ${data.row_count} shown; more rows exist`
    : `${rows.length} visible of ${data.row_count} returned`;
  document.querySelector('#table-note').textContent = data.truncated
    ? `Showing the first ${data.row_count} rows. Ask a narrower question to see the rest.`
    : (rows.length === 0 ? 'No matching rows.' : 'Click a column heading to sort.');
}

function showResult(result) {
  data = result;
  sortColumn = -1;
  sortDirection = 1;
  filter.value = '';
  document.querySelector('#summary').textContent = result.summary || 'The query returned a result without a written summary.';
  document.querySelector('#debug-question').textContent = result.question;
  document.querySelector('#debug-sql').textContent = result.sql;
  document.querySelector('#debug-data').textContent = JSON.stringify({columns: result.columns, rows: result.rows, row_count: result.row_count, truncated: result.truncated}, null, 2);
  document.querySelector('#debug-answer').textContent = result.raw_model_answer;
  displayTable();
  output.classList.remove('hidden');
  document.querySelector('#results-heading').focus({preventScroll: true});
  output.scrollIntoView({behavior: 'smooth', block: 'start'});
}

form.addEventListener('submit', async event => {
  event.preventDefault();
  const text = question.value.trim();
  if (!text || isSubmitting) return;
  isSubmitting = true;
  askButton.disabled = true;
  newQuestionButton.disabled = true;
  setMessage('Generating SQL, querying iLab, and preparing the answer…', true);
  try {
    const response = await fetch('/api/query', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({question: text})});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || 'The query failed.');
    if (result.exit) { setMessage('Type a new question to continue.'); return; }
    setMessage('');
    showResult(result);
  } catch (error) {
    setMessage(error.message);
  } finally {
    isSubmitting = false;
    askButton.disabled = false;
    newQuestionButton.disabled = false;
  }
});

question.addEventListener('keydown', event => { if (event.key === 'Enter' && event.ctrlKey) form.requestSubmit(); });
document.querySelectorAll('.example').forEach(button => button.addEventListener('click', () => { question.value = button.dataset.question; question.focus(); }));
newQuestionButton.addEventListener('click', () => { output.classList.add('hidden'); question.value = ''; question.focus(); window.scrollTo({top: 0, behavior: 'smooth'}); });
filter.addEventListener('input', () => displayTable());
debugToggle.addEventListener('change', () => document.querySelector('#debug').classList.toggle('hidden', !debugToggle.checked));
