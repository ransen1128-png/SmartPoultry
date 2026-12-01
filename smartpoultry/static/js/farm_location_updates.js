(() => {
    const channelName = 'smartpoultry-farm-locations-' + document.body.dataset.owner;
    const channel = typeof BroadcastChannel === 'function' ? new BroadcastChannel(channelName) : null;

    async function lookup(entry, csrf, automatic) {
        const response = await fetch(entry.action, {
            method: 'POST',
            headers: {'Accept': 'application/json', 'X-CSRFToken': csrf},
            body: new URLSearchParams({action: 'locate', automatic: automatic ? '1' : '0'}),
        });
        if (!response.ok || response.redirected) throw new Error('Address lookup failed');
        return (await response.json()).entry;
    }

    window.farmLocationUpdates = {
        lookup,
        send: (key, locating = false) => channel?.postMessage({key, locating}),
        listen: callback => channel?.addEventListener('message', event => callback(event.data)),
    };
})();
