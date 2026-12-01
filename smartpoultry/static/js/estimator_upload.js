(() => {
    const input = document.getElementById('photos');
    const zone = document.getElementById('estimatorDropzone');
    const selection = document.getElementById('photoSelection');
    const previews = document.getElementById('roosterCards');
    const chooseText = document.getElementById('chooseEstimatorPhoto');
    const remove = document.getElementById('removeEstimatorPhoto');
    const removeText = document.getElementById('removeEstimatorPhotoText');
    const maxFiles = Number(input.dataset.maxFiles) || 0;
    const objectUrls = [];

    function updateSelection() {
        for (const url of objectUrls.splice(0)) URL.revokeObjectURL(url);
        previews.replaceChildren();
        const files = Array.from(input.files);
        const count = files.length;
        const tooMany = maxFiles && count > maxFiles;
        input.setCustomValidity(tooMany ? `Select at most ${maxFiles} photos at a time.` : '');
        selection.textContent = tooMany ? `${count} photos selected. The limit is ${maxFiles}.`
            : count === 1 ? `Selected photo: ${files[0].name}`
            : count ? `${count} photos selected` : 'Drag and drop a photo here, or choose a file.';
        zone.classList.toggle('has-photos', count > 0);
        selection.classList.toggle('visually-hidden', count === 1 && !tooMany);
        chooseText.textContent = count === 1 ? 'Change Photo' : count ? 'Change Photos' : 'Choose Photo';
        removeText.textContent = count === 1 ? 'Remove' : 'Remove All';
        remove.hidden = !count;
        if (tooMany) return;

        for (const file of files) {
            const figure = document.createElement('figure');
            const frame = document.createElement('div');
            frame.className = 'estimator-photo-frame';
            const caption = document.createElement('figcaption');
            caption.textContent = file.name;
            if (/^image\/(jpeg|png|webp)$/.test(file.type) || (!file.type && /\.(jpe?g|png|webp)$/i.test(file.name))) {
                const image = document.createElement('img');
                const url = URL.createObjectURL(file);
                objectUrls.push(url);
                image.alt = `Preview of ${file.name}`;
                image.addEventListener('error', () => { frame.textContent = 'Preview unavailable'; }, {once: true});
                image.src = url;
                frame.append(image);
            } else {
                frame.textContent = 'Preview unavailable';
            }
            figure.append(frame, caption);
            previews.append(figure);
        }
    }
    input.addEventListener('change', updateSelection);
    remove.addEventListener('click', () => {
        input.value = '';
        input.dispatchEvent(new Event('change', {bubbles: true}));
        input.focus();
    });
    zone.addEventListener('click', event => {
        if (!input.files.length && !event.target.closest('label, button, input')) input.click();
    });
    ['dragenter', 'dragover'].forEach(name => zone.addEventListener(name, event => {
        event.preventDefault(); zone.classList.add('is-dragging');
    }));
    ['dragleave', 'drop'].forEach(name => zone.addEventListener(name, event => {
        event.preventDefault(); zone.classList.remove('is-dragging');
    }));
    zone.addEventListener('drop', event => {
        if (!event.dataTransfer.files.length) return;
        input.files = event.dataTransfer.files;
        input.dispatchEvent(new Event('change', {bubbles: true}));
    });
    const calibration = document.getElementById('useCalibration');
    function updateCalibration() {
        document.getElementById('calibrationFields').hidden = !calibration.checked;
        document.getElementById('pixelsPerCm').disabled = !calibration.checked;
        calibration.setAttribute('aria-expanded', String(calibration.checked));
    }
    calibration.addEventListener('change', updateCalibration);
    updateCalibration();

    const progress = document.getElementById('estimatorProgress');
    progress.addEventListener('cancel', event => event.preventDefault());
    let currentForm = null;
    for (const form of document.querySelectorAll('[data-estimator-form]')) {
        form.addEventListener('submit', event => {
            if (event.defaultPrevented) return;
            if (currentForm) {
                event.preventDefault();
                return;
            }
            currentForm = form;
            form.setAttribute('aria-busy', 'true');
            progress.showModal();
        });
    }
    window.addEventListener('pageshow', () => {
        updateSelection();
        currentForm?.removeAttribute('aria-busy');
        currentForm = null;
        progress.close();
    });
})();
