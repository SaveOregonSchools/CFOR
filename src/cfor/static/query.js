(() => {
  const select = document.querySelector('#qkey');
  select.addEventListener('change', () => select.form.requestSubmit());
  const dialog = document.querySelector('#module-help-dialog');
  const help = document.querySelector('#module-help-button');
  help.addEventListener('click', () => dialog.showModal());
  document.querySelector('#help-close').addEventListener('click', () => dialog.close());
  dialog.addEventListener('close', () => help.focus());

  const form = document.querySelector('.query-form');
  const progress = form.querySelector('.running-msg');
  const cancel = form.querySelector('#cancel-ask');
  cancel?.addEventListener('click', async () => {
    cancel.disabled = true;
    cancel.textContent = 'Cancelling…';
    try {
      const response = await fetch(cancel.dataset.url, {
        method: 'POST',
        body: new URLSearchParams({job: form.elements.job.value, csrf_token: form.elements.csrf_token.value})
      });
      if (!response.ok || !(await response.json()).cancelled) throw new Error();
    } catch {
      cancel.disabled = false;
      cancel.textContent = 'Retry cancellation';
    }
  });
  const reset = () => {
    form.removeAttribute('aria-busy');
    progress.hidden = true;
    if (cancel) {
      cancel.disabled = false;
      cancel.textContent = 'Cancel';
    }
  };
  form.addEventListener('submit', event => {
    if (event.submitter?.hasAttribute('formaction')) return;
    if (form.hasAttribute('aria-busy')) {
      event.preventDefault();
      return;
    }
    form.setAttribute('aria-busy', 'true');
    progress.hidden = false;
  });
  window.addEventListener('pageshow', reset);
  const output = document.querySelector('.results[data-submitted], .err[role=alert]');
  if (output && output.getBoundingClientRect().top > window.innerHeight - 160) {
    output.focus({preventScroll: true});
    output.scrollIntoView({block: 'start'});
  }
})();
