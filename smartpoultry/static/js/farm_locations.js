(async () => {
    const container = document.getElementById('farmLocationMap');
    const unavailable = document.getElementById('farmMapUnavailable');
    const list = document.getElementById('farmLocationList');
    const editor = document.getElementById('farmLocationEditor');
    const showAll = document.getElementById('showAllFarmLocations');
    const empty = document.getElementById('farmMapEmpty');
    const updates = window.farmLocationUpdates;
    const csrf = container.dataset.csrf;
    const endpoint = container.dataset.locationsUrl;

    function leafletMap() {
        if (!window.L) return null;
        const map = L.map(container, {scrollWheelZoom: true, touchZoom: true}).setView([10.35, 123.76], 9);
        const pair = point => [point.lat, point.lng];
        if (container.dataset.tileUrl) {
            let failed = false;
            const attribution = document.createElement(container.dataset.attributionUrl ? 'a' : 'span');
            attribution.textContent = container.dataset.attribution;
            if (container.dataset.attributionUrl) {
                const url = new URL(container.dataset.attributionUrl, location.href);
                if (url.protocol === 'https:') attribution.href = url.href;
            }
            L.tileLayer(container.dataset.tileUrl, {
                attribution: attribution.outerHTML, maxZoom: 19, referrerPolicy: 'strict-origin-when-cross-origin',
            }).on('loading', () => { failed = false; }).on('tileerror', () => {
                failed = true;
                unavailable.textContent = 'Some map tiles are unavailable. You can still open the saved address in Google Maps.';
                unavailable.hidden = false;
            }).on('load', () => { unavailable.hidden = !failed; }).addTo(map);
        } else {
            unavailable.hidden = false;
        }
        return {
            fit: values => map.stop().fitBounds(values, {padding: [28, 28], maxZoom: 16, animate: false}),
            focus: (value, zoom) => map.setView(value, zoom),
            onClick: callback => map.on('click', event => callback(pair(map.wrapLatLng(event.latlng)))),
            marker(value, {name, draft, drag, content}) {
                const icon = L.divIcon({className: 'farm-map-marker',
                    html: draft ? '<span class="farm-map-pin farm-map-pin-draft"></span>' : '<span class="farm-map-pin"></span>',
                    iconSize: [34, 32], iconAnchor: [17, 27], popupAnchor: [0, -24]});
                const marker = L.marker(value, {icon, title: name, draggable: Boolean(drag)}).addTo(map);
                marker.getElement()?.setAttribute('aria-label', name);
                if (content) marker.bindPopup(content);
                if (drag) marker.on('dragend', () => drag(pair(map.wrapLatLng(marker.getLatLng()))));
                return {
                    move: value => marker.setLatLng(value), remove: () => marker.remove(),
                    open: () => marker.openPopup(), update: content => marker.setPopupContent(content),
                };
            },
        };
    }

    container.hidden = false;
    unavailable.hidden = true;
    let map;
    if (container.dataset.googleKey) {
        try { map = await window.openFarmGoogleMap(container, container.dataset.googleKey); }
        catch (_) {
            unavailable.textContent = 'Google Maps is unavailable. Saved manual pins can still be shown.';
            unavailable.hidden = false;
        }
    }
    map ||= leafletMap();
    if (!map) { container.hidden = true; unavailable.hidden = false; }

    const markers = new Map();
    const activeLookups = new Set();
    const placePositions = new Map();
    let entries = JSON.parse(document.getElementById('farmLocationEntries').textContent);
    const initialSelection = document.getElementById('selectedFarmLocation');
    let selected = initialSelection ? JSON.parse(initialSelection.textContent) : null;
    let draft = null;
    let markersRevision = 0;
    let listRevision = 0;
    let editorRevision = 0;

    function popup(entry) {
        const card = document.createElement('div');
        const name = document.createElement('strong');
        name.textContent = entry.name;
        const address = document.createElement('div');
        address.textContent = entry.address || 'No saved address';
        const link = document.createElement('a');
        link.href = entry.match ? entry.review : entry.details;
        link.textContent = entry.match ? 'Confirm location' : 'View Details';
        if (entry.match) link.addEventListener('click', event => { event.preventDefault(); openEditor(entry); });
        card.append(name, address, link);
        return card;
    }

    function setStatus(key, message) {
        const row = [...list.children].find(row => row.dataset.locationEntry === key);
        const status = row?.querySelector('[data-location-status]');
        if (status) status.textContent = message;
    }

    async function position(location) {
        if (!location) return null;
        if (location.place_id) {
            if (!map?.resolve) return null;
            if (!placePositions.has(location.place_id)) {
                placePositions.set(location.place_id, map.resolve(location.place_id).catch(() => {
                    placePositions.delete(location.place_id);
                    return null;
                }));
            }
            return placePositions.get(location.place_id);
        }
        const values = [location.latitude, location.longitude];
        return values.every(value => value != null && value !== '' && Number.isFinite(Number(value))) ? values.map(Number) : null;
    }

    function fitAll() {
        const points = [...markers.values()].map(pin => pin.point);
        if (draft) points.push(draft.point);
        showAll.disabled = !points.length;
        if (points.length) map.fit(points);
    }

    async function updateMarkers(fit = false) {
        if (!map) return;
        const revision = ++markersRevision;
        let changed = false;
        const wanted = new Set(entries.filter(entry => entry.key !== selected?.key && (entry.confirmed || entry.match))
            .map(entry => entry.key));
        for (const [key, pin] of markers) {
            if (!wanted.has(key)) { pin.marker.remove(); markers.delete(key); changed = true; }
        }
        await Promise.all(entries.filter(entry => wanted.has(entry.key)).map(async entry => {
            const point = await position(entry.confirmed ? entry : entry.match);
            if (revision !== markersRevision) return;
            if (!point) {
                if (!activeLookups.has(entry.key)) setStatus(entry.key, 'Pin not placed. Try moving the pin manually.');
                return;
            }
            let pin = markers.get(entry.key);
            if (pin && pin.suggested !== Boolean(entry.match)) {
                pin.marker.remove();
                markers.delete(entry.key);
                pin = null;
            }
            if (!pin) {
                pin = {marker: map.marker(point, {name: entry.name, draft: Boolean(entry.match), content: popup(entry)}),
                    point, suggested: Boolean(entry.match), label: entry.name + entry.address};
                markers.set(entry.key, pin);
                changed = true;
            } else {
                if (point[0] !== pin.point[0] || point[1] !== pin.point[1]) {
                    pin.marker.move(point);
                    changed = true;
                }
                if (pin.label !== entry.name + entry.address) {
                    pin.marker.update(popup(entry), entry.name);
                    pin.label = entry.name + entry.address;
                }
                pin.point = point;
            }
        }));
        if (revision !== markersRevision) return;
        for (const button of list.querySelectorAll('[data-focus-pin]')) {
            button.hidden = !markers.has(button.dataset.focusPin);
        }
        showAll.disabled = !markers.size && !draft;
        empty.hidden = Boolean(markers.size || selected);
        if (fit && changed && !selected) fitAll();
    }

    async function state(edit = '') {
        const url = new URL(endpoint, location.href);
        if (edit) url.searchParams.set('edit', edit);
        const response = await fetch(url, {headers: {'Accept': 'application/json'}});
        if (!response.ok || response.redirected) throw new Error('Locations could not be loaded');
        return response.json();
    }

    async function refreshList() {
        const revision = ++listRevision;
        try {
            const result = await state();
            if (revision !== listRevision) return;
            entries = result.entries;
            list.innerHTML = result.list_html;
            activeLookups.forEach(key => setStatus(key, 'Locating address…'));
            if (selected && !entries.some(entry => entry.key === selected.key && entry.address_key === selected.address_key)) {
                closeEditor();
            }
            await updateMarkers(true);
        } catch (_) {
            unavailable.textContent = 'Unable to refresh locations. Saved pins are still visible.';
            unavailable.hidden = false;
        }
    }

    function writePosition(point, placeId = '') {
        const form = editor.querySelector('form');
        if (!form || !map) return;
        form.elements.latitude.value = point[0].toFixed(6);
        form.elements.longitude.value = point[1].toFixed(6);
        form.elements.place_id.value = placeId;
        form.querySelector('[type=submit]').disabled = false;
        if (!draft) {
            draft = {marker: map.marker(point, {name: 'Proposed location', draft: true, drag: writePosition}), point};
        } else {
            draft.marker.move(point);
            draft.point = point;
        }
        showAll.disabled = false;
    }

    async function selectPosition(location) {
        const revision = ++editorRevision;
        const point = await position(location);
        if (revision !== editorRevision || !selected) return;
        if (point) {
            writePosition(point, location.place_id);
            map.focus(point, 15);
        }
    }

    function prepareEditor() {
        const suggestion = editor.querySelector('#locationSuggestion');
        if (suggestion && map) suggestion.disabled = false;
        if (selected) selectPosition(selected.match || selected);
    }

    async function openEditor(entry) {
        const revision = ++editorRevision;
        try {
            const result = await state(entry.key);
            if (revision !== editorRevision || !result.selected) return;
            draft?.marker.remove();
            draft = null;
            selected = result.selected;
            editor.innerHTML = result.editor_html;
            prepareEditor();
            updateMarkers();
            editor.scrollIntoView({block: 'nearest'});
        } catch (_) { setStatus(entry.key, 'Location editor unavailable. Please try again.'); }
    }

    function closeEditor() {
        editorRevision++;
        draft?.marker.remove();
        draft = null;
        selected = null;
        editor.replaceChildren();
        updateMarkers();
    }

    async function lookup(entry, automatic) {
        if (activeLookups.has(entry.key)) return;
        activeLookups.add(entry.key);
        setStatus(entry.key, 'Locating address…');
        updates.send(entry.key, true);
        let result;
        try {
            result = await updates.lookup(entry, csrf, automatic);
        } catch (_) {
            result = null;
        } finally {
            activeLookups.delete(entry.key);
            updates.send(entry.key);
        }
        await refreshList();
        if (!result) setStatus(entry.key, 'Pin not placed');
        else if (!automatic && !result.confirmed) openEditor(result);
    }

    list.addEventListener('click', event => {
        const edit = event.target.closest('[data-edit-pin]');
        const focus = event.target.closest('[data-focus-pin]');
        if (edit && map) {
            event.preventDefault();
            const entry = entries.find(entry => entry.key === edit.dataset.editPin);
            if (entry) openEditor(entry);
        } else if (focus) {
            const pin = markers.get(focus.dataset.focusPin);
            if (pin) { container.scrollIntoView({block: 'nearest'}); map.focus(pin.point, 16); pin.marker.open(); }
        }
    });
    list.addEventListener('submit', event => {
        const key = event.target.dataset.locatePin;
        const entry = entries.find(entry => entry.key === key);
        if (!entry || !map) return;
        event.preventDefault();
        lookup(entry, false);
    });
    editor.addEventListener('change', event => {
        if (event.target.id === 'locationSuggestion') {
            const match = event.target.selectedOptions[0];
            if (match) selectPosition({latitude: match.dataset.latitude, longitude: match.dataset.longitude,
                place_id: match.dataset.placeId});
        }
    });
    editor.addEventListener('click', event => {
        if (event.target.closest('[data-close-pin]')) { event.preventDefault(); closeEditor(); }
    });
    editor.addEventListener('submit', async event => {
        event.preventDefault();
        const form = event.target;
        const button = form.querySelector('[type=submit]');
        if (button.disabled) return;
        button.disabled = true;
        try {
            const response = await fetch(form.getAttribute('action'), {method: 'POST', body: new FormData(form),
                headers: {'Accept': 'application/json', 'X-CSRFToken': csrf}});
            if (response.redirected) throw new Error();
            const result = await response.json();
            if (!response.ok) {
                const feedback = editor.querySelector('[data-pin-feedback]');
                feedback.textContent = result.error;
                return;
            }
            closeEditor();
            updates.send(result.entry.key);
            await refreshList();
            setStatus(result.entry.key, 'Location saved.');
        } catch (_) {
            const feedback = editor.querySelector('[data-pin-feedback]');
            if (feedback) feedback.textContent = 'Could not save the pin. Try again.';
        } finally {
            button.disabled = false;
        }
    });

    updates.listen(event => {
        if (typeof event?.key !== 'string') return;
        if (event.locating) activeLookups.add(event.key);
        else activeLookups.delete(event.key);
        refreshList();
    });
    window.addEventListener('focus', refreshList);
    showAll.addEventListener('click', fitAll);
    map?.onClick(point => { if (selected) { editorRevision++; writePosition(point); } });
    prepareEditor();
    updateMarkers(true);
    for (const entry of entries.filter(entry => entry.auto_lookup)) await lookup(entry, true);
})();
