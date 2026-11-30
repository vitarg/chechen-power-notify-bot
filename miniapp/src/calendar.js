import {addDays, calendarPage, formatDate} from './dates.js';

export function installCalendar({range, selected, select, onToggle}) {
  const dialog = document.getElementById('calendar');
  const opener = document.getElementById('calendar-open');
  const title = document.getElementById('month-title');
  const grid = document.getElementById('month-grid');
  const previous = document.getElementById('previous-month');
  const next = document.getElementById('next-month');
  let month;

  function draw(offset = 0) {
    const page = calendarPage(month, offset);
    month = page.month;
    title.textContent = page.title;
    const {first, last} = range();
    previous.hidden = month <= first.slice(0, 7);
    next.hidden = month >= last.slice(0, 7);
    const cells = document.createDocumentFragment();
    for (let n = 1; n <= page.days; n++) {
      const date = month + '-' + String(n).padStart(2, '0');
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = n;
      button.dataset.date = date;
      button.disabled = date < first || date > last;
      button.setAttribute('aria-label', formatDate(date, true));
      button.setAttribute('aria-pressed', String(date === selected()));
      if (date === first) button.setAttribute('aria-current', 'date');
      if (n === 1) button.style.gridColumnStart = page.leading + 1;
      cells.append(button);
    }
    grid.replaceChildren(cells);
    if ((offset > 0 && next.hidden) || (offset < 0 && previous.hidden)) {
      const day = grid.querySelector('[aria-pressed="true"]:enabled') || grid.querySelector('button:enabled');
      day?.focus();
    }
  }

  opener.addEventListener('click', () => {
    month = selected().slice(0, 7);
    draw();
    dialog.showModal();
    grid.querySelector('[aria-pressed="true"]')?.focus({preventScroll: true});
    onToggle();
  });
  previous.addEventListener('click', () => draw(-1));
  next.addEventListener('click', () => draw(1));
  document.getElementById('calendar-close').addEventListener('click', () => dialog.close());
  grid.addEventListener('keydown', event => {
    const offset = {ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7}[event.key];
    if (!offset || !event.target.dataset.date) return;
    event.preventDefault();
    const date = addDays(event.target.dataset.date, offset);
    const {first, last} = range();
    if (date < first || date > last) return;
    if (!date.startsWith(month)) {
      month = date.slice(0, 7);
      draw();
    }
    grid.querySelector(`[data-date="${date}"]`).focus();
  });
  grid.addEventListener('click', event => {
    const button = event.target.closest('button[data-date]');
    if (!button || button.disabled) return;
    select(button.dataset.date);
    dialog.close();
  });
  dialog.addEventListener('click', event => {
    if (event.target !== dialog) return;
    const rect = dialog.getBoundingClientRect();
    if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) {
      dialog.close();
    }
  });
  dialog.addEventListener('close', () => {
    opener.focus({preventScroll: true});
    onToggle();
  });
  return dialog;
}
