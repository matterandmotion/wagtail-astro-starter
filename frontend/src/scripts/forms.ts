// Progressive enhancement for CMS forms: submit with fetch and show the
// success or error panel in place. The form endpoint answers JSON when asked
// with `Accept: application/json`; without JS the same endpoint redirects.
import { trackLead } from './track-lead';

function show(panel: HTMLElement | null, others: (HTMLElement | null)[]): void {
  for (const other of others) other?.classList.remove('is-visible');
  if (!panel) return;
  panel.classList.add('is-visible');
  panel.focus();
}

export function enhanceForms(): void {
  for (const form of document.querySelectorAll<HTMLFormElement>('form[data-cms-form]')) {
    const success = document.getElementById('form-success');
    const failure = document.getElementById('form-error');
    const button = form.querySelector<HTMLButtonElement>('button[type="submit"]');

    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      if (button) button.disabled = true;
      try {
        const response = await fetch(form.action, {
          method: 'POST',
          body: new FormData(form),
          headers: { Accept: 'application/json' },
        });
        if (!response.ok) throw new Error(`Form endpoint answered HTTP ${response.status}`);
        form.hidden = true;
        show(success, [failure]);
        trackLead(form.dataset.formName ?? form.action);
      } catch {
        show(failure, [success]);
        window.turnstile?.reset();
      } finally {
        if (button) button.disabled = false;
      }
    });
  }
}
