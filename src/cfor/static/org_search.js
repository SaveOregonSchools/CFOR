(() => {
  const form = document.querySelector('#filters');
  const dialog = document.querySelector('#org-dialog');
  if (!form?.dataset.searchUrl || !dialog?.showModal) return;

  const query = dialog.querySelector('#org-query');
  const matches = dialog.querySelector('#org-matches');
  const status = dialog.querySelector('#org-status');
  const typeNotice = dialog.querySelector('#org-type');
  const allTypes = dialog.querySelector('#org-all-types');
  const names = new Map();
  let pending, timer, target;

  function element(tag, label) {
    const node = document.createElement(tag);
    if (label) node.textContent = label;
    return node;
  }

  async function lookup(params, signal) {
    const response = await fetch(form.dataset.searchUrl, {
      method: 'POST', signal,
      body: new URLSearchParams({...params, csrf_token: form.elements.csrf_token.value})
    });
    if (!response.ok) throw new Error();
    const data = await response.json();
    for (const row of data.results) names.set(row.id, row.name);
    return data;
  }

  function update(field, value) {
    field.value = value;
    field.dispatchEvent(new Event('input', {bubbles: true}));
    field.dispatchEvent(new Event('change', {bubbles: true}));
  }

  function ids(field) {
    return [...new Set(field.value.split(/[,;\s]+/).filter(Boolean))];
  }

  // ID fields remain authoritative, including after a POST or manual paste.
  // Only label a few IDs so large pasted lists don't take over the form.
  function showSelected(field) {
    const labels = element('div');
    labels.className = 'org-selected';
    field.after(labels);
    let delay;
    function render() {
      clearTimeout(delay);
      labels.replaceChildren();
      const values = ids(field);
      if (!values.length || !values.every(id => /^\d+$/.test(id))) return;
      const visible = values.slice(0, 5);
      const unknown = visible.filter(id => !names.has(id));
      if (unknown.length) {
        const before = field.value;
        delay = setTimeout(async () => {
          try {
            await lookup({ids: unknown.join(',')});
            if (field.value === before) draw();
          } catch { /* Manual IDs remain usable if lookup isn't available. */ }
        }, 300);
      }
      function draw() {
        labels.replaceChildren();
        for (const id of visible) {
          if (!names.has(id)) continue;
          const chip = element('button');
          chip.type = 'button';
          chip.setAttribute('aria-label', `Remove ${names.get(id)} #${id}`);
          chip.append(element('span', `${names.get(id)} · #${id}`), element('b', '×'));
          chip.addEventListener('click', () => {
            update(field, ids(field).filter(value => value !== id).join(', '));
            field.focus();
          });
          labels.append(chip);
        }
        if (values.length > visible.length) {
          labels.append(element('small', `+${values.length - visible.length} more IDs`));
        }
      }
      draw();
    }
    field.addEventListener('input', render);
    window.addEventListener('pageshow', render);
    render();
  }

  function choose(row) {
    const {field, paired, byName, type, typedName} = target;
    if (byName) {
      const name = row.alias || row.name;
      if (field.tagName === 'TEXTAREA') {
        const list = field.value.trim();
        if (!list.split(/[\n;|\t]/).some(item => item.trim() === name)) {
          update(field, list ? list + '\n' + name : name);
        }
      } else {
        update(field, name);
      }
    } else {
      const values = field.name.endsWith('_ids') && !typedName ? ids(field) : [];
      if (!values.includes(row.id)) values.push(row.id);
      if (paired?.value) update(paired, '');
      if (type?.value && allTypes.checked) update(type, '');
      update(field, values.join(', '));
    }
    dialog.close();
  }

  function resultButton(row) {
    const button = element('button');
    button.type = 'button';
    const source = {statement: 'Statement only', transfer: 'Reported by another filer',
      filer: row.last ? 'Last transaction' : ''}[row.source];
    const origin = [source, row.last].filter(Boolean).join(' ');
    const meta = [`#${row.id}`, row.type, origin].filter(Boolean).join(' · ');
    const name = target.byName && row.alias ? row.alias : row.name;
    button.append(element('strong', name), element('small', meta));
    if (row.alias) {
      button.append(element('small', 'Also listed as ' + (target.byName ? row.name : row.alias)));
    }
    button.addEventListener('click', () => choose(row));
    return button;
  }

  function stop() {
    clearTimeout(timer);
    pending?.abort();
    matches.replaceChildren();
  }

  function search() {
    stop();
    const term = query.value.trim();
    if (term.length < 2 && !/^\d$/.test(term)) {
      status.textContent = 'Enter at least two letters or a committee ID.';
      return;
    }
    status.textContent = 'Searching…';
    pending = new AbortController();
    const {signal} = pending;
    timer = setTimeout(async () => {
      try {
        const {results, more} = await lookup({query: term}, signal);
        if (signal.aborted) return;
        status.textContent = more ? 'Showing the first matches. Type more to narrow the list.'
          : results.length ? `${results.length} match${results.length === 1 ? '' : 'es'}`
            : 'No matching committees. Try a shorter name or an ID.';
        matches.replaceChildren(...results.map(resultButton));
        matches.scrollTop = 0;
      } catch {
        if (!signal.aborted) status.textContent = 'Search unavailable. Close this window to enter the filter manually.';
      }
    }, 200);
  }

  function openPicker(field, label, paired, byName) {
    const type = field.name === 'filer_ids' && form.elements.namedItem('committee_type');
    const typedName = !byName && /[^\d,;\s]/.test(field.value) ? field.value.trim() : '';
    target = {field, paired, byName, type, typedName};
    typeNotice.hidden = !type?.value;
    allTypes.checked = false;
    if (type?.value) {
      typeNotice.querySelector('span').textContent =
        `Report filter · ${type.selectedOptions[0].textContent}. Matches show the latest recorded type when available.`;
    }
    dialog.querySelector('#org-target').textContent = label.textContent.trim();
    let guide = byName ? 'Choose a committee to use its recorded name as text.'
      : typedName ? 'Choosing a committee replaces the contents of the ID field.'
      : field.name.endsWith('_ids') ? 'Choose a committee to add its ID. You can add several.'
        : 'Choose a committee to fill in its ID.';
    if (paired?.value) guide += ' Choosing an ID also clears the related name filter.';
    dialog.querySelector('#org-guide').textContent = guide;
    const initial = typedName || paired?.value || (byName && field.tagName !== 'TEXTAREA' ? field.value : '');
    query.value = initial.slice(0, query.maxLength);
    dialog.showModal();
    query.select();
    search();
  }

  query.addEventListener('input', search);
  dialog.querySelector('#org-close').addEventListener('click', () => dialog.close());
  dialog.addEventListener('close', stop);
  dialog.addEventListener('keydown', event => {
    const active = event.target;
    if (event.key === 'ArrowDown' && (active === query || matches.contains(active))) {
      event.preventDefault();
      (active === query ? matches.firstElementChild : active.nextElementSibling)?.focus();
    } else if (event.key === 'ArrowUp' && matches.contains(active)) {
      event.preventDefault();
      (active.previousElementSibling || query).focus();
    } else if (event.key === 'Enter' && active === query && !event.isComposing) {
      event.preventDefault();
      if (matches.childElementCount === 1) matches.firstElementChild.click();
      else matches.firstElementChild?.focus();
    }
  });

  // Some plugins use a wrapping label and others use a separate label + textarea.
  // Keep the trigger outside the label so activating it never edits the ID.
  function attach(field, paired, byName) {
    const label = field.labels?.[0];
    if (!label) return;
    if (label.contains(field)) {
      const wrapper = element('div');
      wrapper.className = label.className;
      wrapper.style.cssText = label.style.cssText;
      label.removeAttribute('class');
      label.removeAttribute('style');
      field.id ||= 'org-' + field.name;
      label.htmlFor = field.id;
      label.replaceWith(wrapper);
      wrapper.append(label);
      for (const node of Array.from(label.childNodes).reverse()) {
        label.after(node);
        if (node === field) break;
      }
      label.querySelector('br')?.remove();
    } else if (label.nextElementSibling?.tagName === 'BR') {
      label.nextElementSibling.remove();
    }
    const heading = element('div');
    heading.className = 'org-heading';
    const trigger = document.querySelector('#org-trigger').content.firstElementChild.cloneNode(true);
    if (byName) trigger.querySelector('span').textContent = 'Find';
    trigger.setAttribute('aria-label', `${trigger.textContent.trim()} · ${label.textContent.trim()}`);
    trigger.addEventListener('click', () => openPicker(field, label, paired, byName));
    label.replaceWith(heading);
    heading.append(label, trigger);
    if (!byName) showSelected(field);
  }

  const idFields = {
    filer_ids: 'filer_name', committee_ids: 'committee_name', other_committee_ids: 'contributor_payee',
    committee_id: null, upstream_id: null
  };
  const nameFields = ['filer_name', 'contributor_payee', 'entity', 'contributor'];
  const fields = form.elements;
  for (const [key, pair] of Object.entries(idFields)) {
    const field = fields.namedItem(key);
    if (field && field.type !== 'hidden') attach(field, pair && fields.namedItem(pair), false);
  }
  for (const key of nameFields) {
    const field = fields.namedItem(key);
    if (!field || field.type === 'hidden') continue;
    if (Object.entries(idFields).some(([id, pair]) => pair === key && fields.namedItem(id))) continue;
    attach(field, null, true);
  }
})();
