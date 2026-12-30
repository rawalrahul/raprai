/**
 * Messages waiting for the AI to finish (above the message box), what each
 * message changed in the project (a card in the chat, Review and Undo), and ↑ to
 * bring back what you sent before.
 * Server side: helm/message_queue.py, helm/turn_changes.py, web_routes/turn_routes.py.
 * DOM APIs only (no innerHTML with user data). Loads before layout.js, which connects
 * and gets the chat so far; _api and _toast (finish.js) are only there once it's clicked.
 */

function _node(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
}

function _sessApi(sid, path, method) {
  return _api(`/sessions/${encodeURIComponent(sid)}/${path}`,
    { method: method || 'GET', headers: { 'x-csrf-token': _csrfToken() } });
}

function _turnBtn(label, title, onClick) {
  const b = _node('button', 'turn-btn', label);
  b.type = 'button';
  b.title = title;
  b.addEventListener('click', async () => {
    b.disabled = true;
    try { await onClick(); } catch (e) { _toast('warning', e.message); } finally { b.disabled = false; }
  });
  return b;
}

// ── Waiting messages ──────────────────────────────────────────────────────────

let _queueShown = '';
function renderQueue(sess) {
  const box = document.getElementById('queue-list');
  if (!box) return;
  const q = (sess && sess.queue) || { items: [], paused: false };
  const key = JSON.stringify([sess && sess.id, sess && sess.busy, q]);
  if (key === _queueShown) return;          // state arrives often; don't rebuild under the mouse
  _queueShown = key;
  box.replaceChildren();
  box.hidden = !q.items.length;
  if (box.hidden) return;
  const sid = sess.id;
  const head = _node('div', 'queue-head');
  const at = q.until && new Date(q.until * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  head.appendChild(_node('span', null, at ? `${sess.name} reached its usage limit. Continues at ${at}`
    : q.paused ? 'On hold' : `Up next for ${sess.name}`));
  if (at) head.appendChild(_turnBtn('Try now', "Don't wait for the limit to reset", () => _sessApi(sid, 'queue/resume', 'POST')));
  if (q.paused) head.appendChild(_turnBtn('Resume', 'Send these now, in order', () => _sessApi(sid, 'queue/resume', 'POST')));
  box.appendChild(head);
  q.items.forEach(item => {
    const row = _node('div', 'queue-row');
    const text = _node('span', 'queue-text', item.text);
    text.title = item.text;
    row.append(text,
      _turnBtn(sess.busy ? 'Stop & send' : 'Send', sess.busy ? 'Stop the current task and send this instead' : 'Send this first',
        () => _sessApi(sid, `queue/${item.id}/now`, 'POST')),
      _turnBtn('Edit', 'Take it back into the message box', async () => {
        const { text: back } = await _sessApi(sid, `queue/${item.id}`, 'DELETE');
        const inp = document.getElementById('inp');
        inp.value = inp.value.trim() ? `${back}\n${inp.value}` : back;
        inp.dispatchEvent(new Event('input'));
        inp.focus();
      }),
      _turnBtn('✕', 'Remove this message', () => _sessApi(sid, `queue/${item.id}`, 'DELETE')));
    row.lastChild.setAttribute('aria-label', 'Remove this message');
    box.appendChild(row);
  });
}

// ── What a message changed ────────────────────────────────────────────────────

function _plusMinus(c) {
  const s = _node('span', 'turn-counts');
  s.append(_node('span', 'turn-add', `+${c.added}`), ' ', _node('span', 'turn-del', `−${c.removed}`));
  return s;
}

function _undoBtn(sid, c) {
  return c.undone
    ? _turnBtn('Redo', 'Put these changes back', () => _sessApi(sid, `changes/${c.turn}/redo`, 'POST'))
    : _turnBtn('Undo', 'Put these files back the way they were before this message', () => _sessApi(sid, `changes/${c.turn}/undo`, 'POST'));
}

function fillChangesCard(card, sid, c) {
  card.replaceChildren();
  card.classList.toggle('undone', !!c.undone);
  const more = c.count - c.names.length;
  const what = _node('div', 'turn-what');
  what.append(_node('strong', null, `${c.count} file${c.count === 1 ? '' : 's'} changed`), ' ', _plusMinus(c));
  if (c.undone) what.append(' ', _node('span', 'turn-tag', 'Undone'));
  const names = _node('div', 'turn-names', c.names.join(', ') + (more > 0 ? ` and ${more} more` : ''));
  const left = _node('div', 'turn-left');
  left.append(what, names);
  card.append(left, _turnBtn('Review', 'See exactly what changed', () => openChanges(sid, c.turn)), _undoBtn(sid, c));
}

function changesCard(m) {
  const card = _node('div', 'turn-card');
  card.dataset.turn = m.changes.turn;
  fillChangesCard(card, m.session_id, m.changes);
  return card;
}

/** An undo or redo, from this window or another one. */
function onTurnChanges(d) {
  _liveHistory.forEach(m => { if (m.changes && m.changes.turn === d.changes.turn) m.changes = d.changes; });
  document.querySelectorAll(`.turn-card[data-turn="${CSS.escape(d.changes.turn)}"]`)
    .forEach(card => fillChangesCard(card, d.session_id, d.changes));
  const foot = document.querySelector(`#changes-modal[data-turn="${CSS.escape(d.changes.turn)}"] .turn-foot`);
  if (foot) {
    foot.replaceChildren(_undoBtn(d.session_id, d.changes));
    foot.firstChild.focus();
  }
}

function _diffLines(text) {
  const pre = _node('pre', 'turn-diff');
  let body = false;                          // skip git's own header lines
  text.replace(/\n$/, '').split('\n').forEach(line => {
    if (line.startsWith('@@')) body = true;
    if (!body) {
      if (line.startsWith('Binary files')) pre.appendChild(_node('div', null, 'Binary file changed'));
      return;
    }
    const kind = { '+': 'add', '-': 'del', '@': 'hunk' }[line[0]];
    pre.appendChild(_node('div', kind || null, line || ' '));
  });
  if (!pre.childNodes.length) pre.appendChild(_node('div', null, 'No lines to show (an empty file, or only its permissions changed)'));
  return pre;
}

async function openChanges(sid, turn) {
  const data = await _sessApi(sid, `changes/${turn}`);
  document.getElementById('changes-modal')?.remove();
  const overlay = _node('div', 'modal-overlay open');
  overlay.id = 'changes-modal';
  overlay.dataset.turn = turn;
  const back = document.activeElement;
  // On document: Undo replaces its own button, which drops the focus out of the dialog.
  const onKey = e => { if (e.key === 'Escape') { e.stopPropagation(); close(); } };
  const close = () => {
    document.removeEventListener('keydown', onKey, true);
    overlay.remove();
    if (back && back.isConnected) back.focus();
  };
  document.addEventListener('keydown', onKey, true);
  overlay.addEventListener('click', e => { if (e.target === overlay) close(); });
  const box = _node('div', 'modal-box turn-modal');
  box.setAttribute('role', 'dialog');
  box.setAttribute('aria-modal', 'true');
  box.setAttribute('aria-label', 'What this message changed');
  const head = _node('div', 'modal-header');
  const title = _node('h3', null, `${data.count} file${data.count === 1 ? '' : 's'} changed `);
  title.appendChild(_plusMinus(data));
  const x = _node('button', 'modal-close', '✕');
  x.type = 'button';
  x.setAttribute('aria-label', 'Close');
  x.addEventListener('click', close);
  head.append(title, x);

  const body = _node('div', 'turn-body');
  body.appendChild(_node('div', 'turn-prompt', data.prompt));
  if (data.shared.length) {
    body.appendChild(_node('div', 'turn-note',
      `${data.shared.join(', ')} was working in this project at the same time, so some of these changes may be from there.`));
  }
  data.files.forEach((f, i) => {
    const d = _node('details', 'turn-file');
    const sum = _node('summary');
    sum.append(_node('span', 'turn-path', f.path));
    if (f.status !== 'modified') sum.append(_node('span', 'turn-tag', f.status === 'added' ? 'New' : 'Deleted'));
    sum.append(_plusMinus(f));
    d.appendChild(sum);
    d.addEventListener('toggle', async () => {
      if (!d.open || d.dataset.loaded) return;
      d.dataset.loaded = '1';
      try {
        const r = await _sessApi(sid, `changes/${turn}/file?path=${encodeURIComponent(f.path)}`);
        d.appendChild(_diffLines(r.diff));
        if (r.cut) d.appendChild(_node('div', 'turn-note', 'This is a long one: only the first part is shown.'));
      } catch (e) {
        delete d.dataset.loaded;
        _toast('warning', e.message);
      }
    });
    if (i < 3 && f.added + f.removed <= 300) d.open = true;
    body.appendChild(d);
  });
  const foot = _node('div', 'turn-foot');
  foot.appendChild(_undoBtn(sid, data));
  box.append(head, body, foot);
  overlay.appendChild(box);
  document.body.appendChild(overlay);
  x.focus();
}

// ── ↑ brings back what you sent before ────────────────────────────────────────

let _recall = null;                          // {sid, at, text}: what ↑ last put in the box
(function () {
  const inp = document.getElementById('inp');
  inp.addEventListener('keydown', e => {
    if ((e.key !== 'ArrowUp' && e.key !== 'ArrowDown') || e.shiftKey || e.ctrlKey || e.metaKey || e.altKey || e.isComposing) return;
    // Only in an empty box, or while the recalled message is still as it was: once edited, it's a draft.
    const going = _recall && _recall.sid === _focusedId && inp.value === _recall.text;
    if (inp.value && !going) return;
    if (e.key === 'ArrowDown' && !going) return;
    const sent = _liveHistory.filter(m => m.role === 'user' && m.session_id === _focusedId).map(m => m.content)
      .filter((t, i, all) => t && t !== all[i - 1]);
    const at = (going ? Math.min(_recall.at, sent.length) : sent.length) + (e.key === 'ArrowUp' ? -1 : 1);
    if (at < 0 || !sent.length) return;
    e.preventDefault();
    const text = at < sent.length ? sent[at] : '';
    _recall = text ? { sid: _focusedId, at, text } : null;
    inp.value = text;
    inp.dispatchEvent(new Event('input'));
    inp.setSelectionRange(text.length, text.length);
  });
})();
