(() => {
    const container = document.getElementById('farmLocationMap');
    const status = document.getElementById('farmMapUnavailable');
    const suggestion = document.getElementById('locationSuggestion');
    const form = document.getElementById('farmPinForm');
    const selected = document.getElementById('selectedFarmLocation');
    const selectedKey = selected ? JSON.parse(selected.textContent) : null;

    if (suggestion && form) {
        suggestion.disabled = false;
        suggestion.addEventListener('change', () => {
            const match = suggestion.selectedOptions[0];
            form.elements.latitude.value = match.dataset.latitude;
            form.elements.longitude.value = match.dataset.longitude;
            form.elements.longitude.dispatchEvent(new Event('change'));
        });
    }
    if (!window.L) return;

    function attribution() {
        const label = document.createElement('span');
        label.textContent = container.dataset.attribution;
        const link = document.createElement('a');
        link.href = container.dataset.attributionUrl;
        if (!container.dataset.attributionUrl || link.protocol !== 'https:') return label.innerHTML;
        link.textContent = label.textContent;
        return link.outerHTML;
    }

    function markerIcon(draft = false) {
        return L.divIcon({
            className: 'farm-map-marker',
            html: draft ? '<span class="farm-map-pin farm-map-pin-draft"></span>' : '<span class="farm-map-pin"></span>',
            iconSize: [34, 32],
            iconAnchor: [17, 27],
            popupAnchor: [0, -24],
        });
    }

    function popup(pin) {
        const card = document.createElement('div');
        const name = document.createElement('strong');
        name.textContent = pin.name;
        const address = document.createElement('div');
        address.textContent = pin.address || 'No saved address';
        const details = document.createElement('a');
        details.href = pin.details;
        details.textContent = 'View Details';
        card.append(name, address, details);
        return card;
    }

    container.hidden = false;
    const map = L.map(container, {scrollWheelZoom: true, touchZoom: true}).setView([10.35, 123.76], 9);
    status.hidden = true;
    if (container.dataset.tileUrl) {
        let tileFailed = false;
        L.tileLayer(container.dataset.tileUrl, {
            attribution: attribution(), maxZoom: 19, referrerPolicy: 'strict-origin-when-cross-origin',
        }).on('loading', () => {
            tileFailed = false;
        }).on('tileerror', () => {
            tileFailed = true;
            status.textContent = 'Some map tiles are unavailable. You can still use the location list and enter coordinates.';
            status.hidden = false;
        }).on('load', () => { status.hidden = !tileFailed; }).addTo(map);
    } else {
        status.hidden = false;
    }

    const markers = new Map();
    const pins = JSON.parse(document.getElementById('farmLocationPins').textContent);
    for (const pin of pins) {
        if (pin.key === selectedKey) continue;
        const marker = L.marker([Number(pin.latitude), Number(pin.longitude)], {
            icon: markerIcon(), title: pin.name,
        }).addTo(map).bindPopup(popup(pin));
        marker.getElement()?.setAttribute('aria-label', pin.name);
        markers.set(pin.key, marker);
    }
    if (markers.size) {
        const coordinates = Array.from(markers.values(), marker => marker.getLatLng());
        map.fitBounds(coordinates, {padding: [28, 28], maxZoom: 16});
    }
    for (const button of document.querySelectorAll('[data-focus-pin]')) {
        const marker = markers.get(button.dataset.focusPin);
        if (!marker) continue;
        button.hidden = false;
        button.addEventListener('click', () => {
            container.scrollIntoView({block: 'nearest'});
            map.setView(marker.getLatLng(), Math.max(16, map.getZoom()));
            marker.openPopup();
        });
    }
    if (!form) return;

    const latitude = form.elements.latitude;
    const longitude = form.elements.longitude;
    let draft;
    function moveDraft(point) {
        if (!draft) {
            draft = L.marker(point, {icon: markerIcon(true), draggable: true, title: 'Proposed location'})
                .addTo(map);
            draft.on('dragend', () => writePosition(draft.getLatLng()));
        }
        draft.setLatLng(point);
    }

    function writePosition(point) {
        const wrapped = map.wrapLatLng(point);
        latitude.value = wrapped.lat.toFixed(6);
        longitude.value = wrapped.lng.toFixed(6);
        moveDraft(wrapped);
    }

    function readPosition() {
        if (latitude.value === '' || longitude.value === '' || !latitude.validity.valid || !longitude.validity.valid) return;
        const point = [latitude.valueAsNumber, longitude.valueAsNumber];
        moveDraft(point);
        map.setView(point, Math.max(14, map.getZoom()));
    }

    map.on('click', event => writePosition(event.latlng));
    latitude.addEventListener('change', readPosition);
    longitude.addEventListener('change', readPosition);
    readPosition();
})();
