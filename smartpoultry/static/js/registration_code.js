(() => {
    const fields = Array.from(document.querySelectorAll('[data-code-digit]'));
    function fillDigits(index, value) {
        const digits = value.replace(/[^0-9]/g, '').slice(0, fields.length);
        const start = digits.length === fields.length ? 0 : index;
        for (const [offset, digit] of Array.from(digits).entries()) {
            if (fields[start + offset]) fields[start + offset].value = digit;
        }
        if (digits.length) fields[Math.min(start + digits.length, fields.length - 1)].focus();
    }
    for (const [index, field] of fields.entries()) {
        field.addEventListener('input', () => {
            const value = field.value;
            field.value = '';
            fillDigits(index, value);
        });
        field.addEventListener('paste', event => {
            event.preventDefault();
            fillDigits(index, event.clipboardData.getData('text'));
        });
        field.addEventListener('keydown', event => {
            if (event.key === 'Backspace' && !field.value && index > 0) fields[index - 1].focus();
        });
    }
    const resend = document.getElementById('resendRegistrationCode');
    if (!resend) return;
    const readyAt = Date.now() + Number(resend.dataset.wait) * 1000;
    function updateResend() {
        const seconds = Math.max(0, Math.ceil((readyAt - Date.now()) / 1000));
        resend.disabled = seconds > 0;
        resend.textContent = seconds ? 'Resend code in ' + seconds + 's' : 'Resend code';
        if (seconds) setTimeout(updateResend, 250);
    }
    updateResend();
})();
