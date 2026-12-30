function ensureDialog() {
  let dialog = document.querySelector('#ambient-action-dialog');
  if (dialog) return dialog;
  dialog = document.createElement('dialog');
  dialog.id = 'ambient-action-dialog';
  dialog.className = 'action-dialog';
  document.body.append(dialog);
  return dialog;
}

function closeWith(dialog, value) {
  dialog.returnValue = value;
  dialog.close(value);
}

export function confirmAction({ title, message, confirmLabel = 'Confirmer', destructive = false, details = '' }) {
  return new Promise((resolve) => {
    const dialog = ensureDialog();
    dialog.innerHTML = `<form method="dialog"><div class="dialog__head"><h2></h2></div><div class="dialog__body"><p class="action-dialog__message"></p><p class="muted action-dialog__details" hidden></p></div><div class="dialog__foot"><button class="btn ghost action-dialog-cancel" type="button">Annuler</button><button class="btn action-dialog-confirm" type="button"></button></div></form>`;
    dialog.querySelector('h2').textContent = title || 'Confirmer';
    dialog.querySelector('.action-dialog__message').textContent = message || '';
    const detailNode = dialog.querySelector('.action-dialog__details');
    if (details) { detailNode.hidden = false; detailNode.textContent = details; }
    const confirm = dialog.querySelector('.action-dialog-confirm');
    confirm.textContent = confirmLabel;
    if (destructive) confirm.classList.add('danger');
    const finish = (value) => { cleanup(); closeWith(dialog, value ? 'confirm' : 'cancel'); resolve(value); };
    const onCancel = () => finish(false);
    const onConfirm = () => finish(true);
    const onClose = () => { cleanup(); resolve(dialog.returnValue === 'confirm'); };
    const cleanup = () => {
      dialog.querySelector('.action-dialog-cancel')?.removeEventListener('click', onCancel);
      confirm?.removeEventListener('click', onConfirm);
      dialog.removeEventListener('cancel', onCancel);
      dialog.removeEventListener('close', onClose);
    };
    dialog.querySelector('.action-dialog-cancel').addEventListener('click', onCancel);
    confirm.addEventListener('click', onConfirm);
    dialog.addEventListener('cancel', onCancel);
    dialog.addEventListener('close', onClose, { once: true });
    dialog.showModal();
    confirm.focus();
  });
}

export function promptText({ title, label, value = '', placeholder = '', confirmLabel = 'Enregistrer', required = true }) {
  return new Promise((resolve) => {
    const dialog = ensureDialog();
    dialog.innerHTML = `<form><div class="dialog__head"><h2></h2></div><div class="dialog__body"><div class="field"><label for="ambient-action-input"></label><input class="input" id="ambient-action-input" autocomplete="off" /></div></div><div class="dialog__foot"><button class="btn ghost action-dialog-cancel" type="button">Annuler</button><button class="btn action-dialog-confirm" type="submit"></button></div></form>`;
    dialog.querySelector('h2').textContent = title || 'Modifier';
    dialog.querySelector('label').textContent = label || 'Valeur';
    const input = dialog.querySelector('#ambient-action-input');
    input.value = value;
    input.placeholder = placeholder;
    input.required = required;
    dialog.querySelector('.action-dialog-confirm').textContent = confirmLabel;
    const form = dialog.querySelector('form');
    const finish = (result) => { cleanup(); closeWith(dialog, result == null ? 'cancel' : 'confirm'); resolve(result); };
    const onCancel = () => finish(null);
    const onSubmit = (event) => {
      event.preventDefault();
      const next = input.value.trim();
      if (required && !next) { input.focus(); return; }
      finish(next);
    };
    const onClose = () => { cleanup(); if (dialog.returnValue !== 'confirm') resolve(null); };
    const cleanup = () => {
      dialog.querySelector('.action-dialog-cancel')?.removeEventListener('click', onCancel);
      form?.removeEventListener('submit', onSubmit);
      dialog.removeEventListener('cancel', onCancel);
      dialog.removeEventListener('close', onClose);
    };
    dialog.querySelector('.action-dialog-cancel').addEventListener('click', onCancel);
    form.addEventListener('submit', onSubmit);
    dialog.addEventListener('cancel', onCancel);
    dialog.addEventListener('close', onClose, { once: true });
    dialog.showModal();
    input.focus();
    input.select();
  });
}
