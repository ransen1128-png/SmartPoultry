window.openFarmGoogleMap = async (element, key) => {
    if (!window.google?.maps?.importLibrary) {
        await new Promise((resolve, reject) => {
            const script = document.createElement('script');
            const timer = setTimeout(() => reject(new Error('Google Maps took too long to load')), 8000);
            window.loadSmartPoultryGoogleMap = () => { clearTimeout(timer); resolve(); };
            script.onerror = () => { clearTimeout(timer); reject(new Error('Google Maps could not load')); };
            script.src = 'https://maps.googleapis.com/maps/api/js?' + new URLSearchParams({
                key, loading: 'async', callback: 'loadSmartPoultryGoogleMap',
            });
            script.referrerPolicy = 'strict-origin-when-cross-origin';
            document.head.append(script);
        });
    }
    const {Map, InfoWindow} = await google.maps.importLibrary('maps');
    const {Marker} = await google.maps.importLibrary('marker');
    const {Geocoder} = await google.maps.importLibrary('geocoding');
    const map = new Map(element, {
        center: {lat: 10.35, lng: 123.76}, zoom: 9, gestureHandling: 'greedy',
        mapTypeControl: false, streetViewControl: false, fullscreenControl: false, zoomControl: true,
    });
    const popup = new InfoWindow();
    const geocoder = new Geocoder();
    const point = coords => ({lat: coords[0], lng: coords[1]});
    const coords = point => [point.lat(), point.lng()];
    return {
        async resolve(placeId) {
            const {results} = await geocoder.geocode({placeId});
            return coords(results[0].geometry.location);
        },
        fit(points) {
            if (points.length === 1) { this.focus(points[0], 16); return; }
            const bounds = new google.maps.LatLngBounds();
            points.forEach(value => bounds.extend(point(value)));
            map.fitBounds(bounds, 28);
        },
        focus(value, zoom) { map.setCenter(point(value)); map.setZoom(zoom); },
        onClick(callback) { map.addListener('click', event => callback(coords(event.latLng))); },
        marker(value, {name, draft, drag, content}) {
            const marker = new Marker({
                map, position: point(value), title: name, draggable: Boolean(drag),
                icon: {
                    path: 'M0 0C-3-5-11-12-11-22a11 11 0 0 1 22 0C11-12 3-5 0 0Z',
                    fillColor: draft ? '#875118' : '#c82433',
                    fillOpacity: 1, strokeColor: '#fff', strokeWeight: 2,
                },
            });
            const open = () => { if (content) { popup.setContent(content); popup.open({map, anchor: marker}); } };
            marker.addListener('click', open);
            if (drag) marker.addListener('dragend', event => drag(coords(event.latLng)));
            return {move: value => marker.setPosition(point(value)), remove: () => marker.setMap(null), open,
                update: (card, title) => { content = card; marker.setTitle(title); }};
        },
    };
};
