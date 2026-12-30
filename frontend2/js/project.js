/**
 * The project of the open chat: commit, push and pull request (the Commit button next
 * to the project folder), separate copies, and switching the chat to another AI.
 * Server side: helm/project_git.py, helm/ai_switch.py, web_routes/git_routes.py.
 * DOM APIs only. Loads after turns.js (its helpers) and before layout.js, which connects.
 */

/** Called with every state update. */
function renderProject(sess) {
  document.getElementById('git-btn').hidden = !(sess && sess.git);
  document.getElementById('copy-tag').hidden = !(sess && sess.copy);
  document.getElementById('copy-choice').hidden = !!sess && !sess.git;
}

// ── The AI menu ───────────────────────────────────────────────────────────────

/** Whether the next new chat gets a separate copy; asking also unticks it. */
function takeCopyChoice() {
  const box = document.getElementById('new-in-copy');
  const on = box.checked && !box.closest('label').hidden;
  box.checked = false;
  return on;
}

async function fillSwitchMenu() {
  const list = document.getElementById('switch-ai-list');
  const wrap = document.getElementById('switch-ai');
  const sess = _sessions.find(s => s.id === _focusedId);
  wrap.hidden = !sess;
  if (!sess) return;
  const ais = (await availableAis()).map(a => ({ key: a.key, name: a.name }));
  document.querySelectorAll('.acp-menu-item[data-acp]').forEach(b => {
    if (!ais.some(a => a.key === b.dataset.acp)) ais.push({ key: b.dataset.acp, name: b.dataset.name });
  });
  ais.push({ key: 'shell', name: 'Shell' });
  list.replaceChildren(...ais.filter(a => a.key !== (sess.ai || 'shell')).map(a => {
    const b = _node('button', 'ai-menu-item', a.name);
    b.type = 'button';
    b.setAttribute('role', 'menuitem');
    b.addEventListener('click', () => { cmd('switch_ai:' + a.key); closeAiMenu(); wrap.open = false; });
    return b;
  }));
}
document.getElementById('switch-ai').addEventListener('toggle', e => {
  if (e.target.open) fillSwitchMenu().then(() => e.target.scrollIntoView({ block: 'nearest' }));
});

// ── Commit, push, pull request ────────────────────────────────────────────────

function _field(label, input) {
  const l = _node('label', 'git-field');
  l.append(_node('span', null, label), input);
  return l;
}

async function openGit() {
  const sid = _focusedId;
  const opener = document.getElementById('git-btn');
  if (!sid || document.getElementById('git-modal')) return;
  opener.disabled = true;
  let d;
  try { d = await _sessApi(sid, 'git'); } catch (e) { _toast('warning', e.message); return; } finally { opener.disabled = false; }

  const overlay = _node('div', 'modal-overlay open');
  overlay.id = 'git-modal';
  let working = false;
  const close = () => {
    document.removeEventListener('keydown', onKey, true);
    overlay.remove();
    opener.focus();
  };
  const onKey = e => { if (e.key === 'Escape') { e.stopPropagation(); if (!working) close(); } };
  document.addEventListener('keydown', onKey, true);
  overlay.addEventListener('mousedown', e => { if (e.target === overlay && !working) close(); });

  const box = _node('div', 'modal-box turn-modal');
  box.setAttribute('role', 'dialog');
  box.setAttribute('aria-modal', 'true');
  box.setAttribute('aria-label', 'Commit and push');
  const head = _node('div', 'modal-header');
  const x = _node('button', 'modal-close', '✕');
  x.type = 'button';
  x.setAttribute('aria-label', 'Close');
  x.addEventListener('click', () => { if (!working) close(); });
  head.append(_node('h3', null, `${d.project}${d.branch ? ` · ${d.branch}` : ''}`), x);

  const body = _node('div', 'turn-body');
  const foot = _node('div', 'turn-foot');
  box.append(head, body, foot);
  overlay.appendChild(box);
  document.body.appendChild(overlay);

  // Files, all ticked
  const boxes = [];
  const counts = _node('span', 'git-count');
  if (d.files.length) {
    const all = _node('input');
    all.type = 'checkbox';
    all.checked = true;
    const top = _node('label', 'git-file git-all');
    top.append(all, counts);
    const list = _node('div', 'git-files');
    d.files.forEach(f => {
      const c = _node('input');
      c.type = 'checkbox';
      c.checked = true;
      c.value = f.path;
      const row = _node('label', 'git-file');
      row.append(c, _node('span', 'turn-path', f.path));
      if (f.status !== 'modified') row.append(_node('span', 'turn-tag', f.status === 'added' ? 'New' : 'Deleted'));
      row.append(_plusMinus(f));
      boxes.push(c);
      list.appendChild(row);
    });
    all.addEventListener('change', () => { boxes.forEach(c => { c.checked = all.checked; }); update(); });
    list.addEventListener('change', () => update());
    body.append(top, list);
    if (d.more_files) body.appendChild(_node('div', 'turn-note', `${d.more_files} more files aren't shown. Commit those in a terminal.`));
  } else {
    body.appendChild(_node('div', 'turn-prompt', d.unpushed
      ? `Everything is committed. ${d.unpushed} commit${d.unpushed === 1 ? '' : 's'} not pushed yet.`
      : 'Nothing to commit: no files changed since the last commit.'));
  }

  const msg = _node('textarea');
  msg.rows = 2;
  msg.value = d.message;
  msg.placeholder = 'What changed, in one line';
  if (d.files.length) body.appendChild(_field('Message', msg));
  const branch = _node('input');
  branch.type = 'text';
  branch.spellcheck = false;
  branch.placeholder = d.branch ? `Leave empty to stay on ${d.branch}` : 'A name, such as fix-login';
  if (d.files.length || d.unpushed || !d.branch) body.appendChild(_field('New branch', branch));
  if (d.pr_into) body.appendChild(_node('div', 'turn-prompt', `Pull requests go to ${d.pr_into}.`));
  else if (!d.remote) body.appendChild(_node('div', 'turn-prompt', 'This project has no remote, such as GitHub, to push to yet.'));
  const said = _node('div', 'turn-note git-said');
  said.setAttribute('role', 'status');
  said.hidden = true;
  body.appendChild(said);

  const picked = () => boxes.filter(c => c.checked).map(c => c.value);
  const run = (label, title, path, makeBody, done) => {
    const b = _node('button', 'turn-btn', label);
    b.type = 'button';
    b.title = title;
    b.addEventListener('click', async () => {
      working = true;
      said.hidden = false;
      said.textContent = 'Working…';
      foot.querySelectorAll('button').forEach(n => { n.disabled = true; });
      try {
        const payload = makeBody && makeBody();
        done(await _api(`/sessions/${encodeURIComponent(sid)}/${path}`, {
          method: 'POST', body: JSON.stringify(payload || {}),
          headers: { 'Content-Type': 'application/json', 'x-csrf-token': _csrfToken() },
        }));
      } catch (e) {
        said.textContent = e.message;
        working = false;
        update();
      }
      working = false;
    });
    foot.appendChild(b);
    return b;
  };
  const publish = (push, pr) => () => ({ files: picked(), message: msg.value, new_branch: branch.value.trim(), push, pr });
  const finish = r => {
    foot.replaceChildren(_turnBtn('Close', 'Close this window', close));
    foot.firstChild.focus();
    if (r.problem) { said.textContent = r.problem; return; }
    const parts = [];
    if (r.committed) parts.push(`Committed ${r.committed} file${r.committed === 1 ? '' : 's'} to ${r.branch}.`);
    if (r.pushed) parts.push('Pushed.');
    said.textContent = parts.join(' ');
    if (r.pr) {
      const a = _node('a', 'git-link', r.pr.created ? (r.pr.existed ? 'Open the pull request (it was already open)' : 'Open the pull request')
        : 'Finish the pull request on GitHub');
      a.href = r.pr.url;
      a.target = '_blank';
      a.rel = 'noopener';
      said.append(' ', a);
    }
  };

  const add = d.copy && run('Add to project', 'Bring what this copy changed into your project folder, not committed',
    'git/add-to-project', null, r => {
      said.textContent = `Added ${r.files} changed file${r.files === 1 ? '' : 's'} to your project, not committed yet.`;
      foot.replaceChildren(_turnBtn('Close', 'Close this window', close));
    });
  const commit = run('Commit', 'Save the ticked files as a commit on this computer', 'git', publish(false, false), finish);
  const push = d.remote && run('', `Send it to ${d.remote}`, 'git', publish(true, false), finish);
  const pr = d.pr_into && run('', 'Ask to merge this branch on GitHub', 'git', publish(true, true), finish);

  function update() {
    const n = picked().length;
    const fresh = branch.value.trim();
    const onDefault = !fresh && (!d.branch || d.branch === d.default_branch);
    const ready = n ? !!msg.value.trim() : !boxes.length && !!(d.unpushed || fresh);
    counts.textContent = `${n} of ${boxes.length} changed files`;
    if (add) add.disabled = false;
    commit.hidden = !boxes.length;
    commit.disabled = !n || !msg.value.trim() || (!d.branch && !fresh);
    if (push) {
      push.textContent = n ? 'Commit & push' : 'Push';
      push.disabled = !ready || (!d.branch && !fresh);
    }
    if (pr) {
      pr.textContent = n ? 'Commit, push & open pull request' : 'Open pull request';
      pr.disabled = onDefault || (n ? !msg.value.trim() : false);
      pr.title = onDefault ? 'A pull request needs a new branch: fill in its name first' : 'Ask to merge this branch on GitHub';
    }
  }
  msg.addEventListener('input', update);
  branch.addEventListener('input', update);
  update();
  (boxes.length ? msg : x).focus();
}
