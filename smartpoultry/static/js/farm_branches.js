/* AJAX is progressive enhancement: the same owner-scoped forms support normal POSTs. */
(() => {
    const list = document.getElementById('branchList');
    const search = document.getElementById('branchSearchForm');
    if (!list || !search) return;
    paginateTableRows("farmBranchRows");
    const lookupStatus = document.getElementById('farmLookupStatus');
    let lookupSequence = 0;
    const pending = new WeakSet();
    document.addEventListener('hidden.bs.modal', event => {
        if (event.target.id !== 'addBranchModal') return;
        // A page rendered after a failed POST can contain the attempted values
        // as HTML defaults; Add Branch must still reopen as a fresh draft.
        const form = document.getElementById('addBranchForm');
        for (const name of ['branch_name', 'address', 'contact_number', 'description']) {
            const field = form.elements.namedItem(name);
            if (field) field.value = '';
        }
        if (form.elements.status) form.elements.status.value = 'active';
    });
    let searchController;
    let revision = 0;
    function updateList(data) {
        list.innerHTML = data.html;
        paginateTableRows("farmBranchRows");
        list.inert = false;
        if (data.query !== undefined) search.elements.q.value = data.query;
        if (data.status_filter !== undefined) search.elements.status.value = data.status_filter;
        if (data.has_branches !== undefined) {
            document.getElementById('farmBranchesTitle').textContent = data.has_branches ? 'Farm Branches' : 'Farm Information';
            document.getElementById('branchSearchArea').hidden = !data.has_branches;
            document.getElementById('branchSectionDescription').hidden = !data.has_branches;
            document.getElementById('farmPageDescription').textContent = data.has_branches ? 'Manage your poultry farm branches' : 'View your farm information';
        }
    }
    function clearErrors(form) {
        form.querySelectorAll('[data-branch-error]').forEach(node => node.remove());
        form.querySelectorAll('[aria-invalid]').forEach(node => {node.removeAttribute('aria-invalid');node.classList.remove('is-invalid');});
    }
    function fieldErrors(form, errors) {
        for (const [name, details] of Object.entries(errors || {})) {
            const field = form.elements.namedItem(name);
            if (!field) continue;
            field.setAttribute('aria-invalid', 'true');field.classList.add('is-invalid');
            const text = document.createElement('div');text.dataset.branchError='';text.className='invalid-feedback';
            text.textContent=details.map(error => error.message).join(' ');field.after(text);
        }
    }
    async function closeSavedForm(form) {
        delete form.dataset.spDirty;
        const modal = form.closest('.modal');
        if (!modal || !modal.classList.contains('show')) return;
        await new Promise(resolve => {
            modal.addEventListener('hidden.bs.modal', resolve, {once:true});
            bootstrap.Modal.getInstance(modal).hide();
        });
        if (modal.id !== 'addBranchModal') bootstrap.Modal.getInstance(modal)?.dispose();
    }
    document.addEventListener('submit', async event => {
        const form = event.target.closest('[data-branch-form]');
        if (!form) return;
        event.preventDefault();
        if (pending.has(form) || !form.reportValidity()) return;
        pending.add(form);clearErrors(form);
        const buttons = [...form.querySelectorAll('[type=submit]')];buttons.forEach(button => button.disabled=true);
        const data = new FormData(form);data.set('q', search.elements.q.value);
        data.set('status_filter', search.elements.status.value);
        try {
            const response = await fetch(form.getAttribute('action'), {method:'POST',body:data,
                headers:{'Accept':'application/json','X-CSRFToken':form.elements.csrfmiddlewaretoken.value,
                    'X-Farm-Live-Lookup':'1'}});
            if (response.redirected || !response.headers.get('content-type')?.includes('application/json') || response.status >= 500) throw new Error('unconfirmed');
            const result = await response.json();
            if (!response.ok) {
                fieldErrors(form,result.errors);
                const errors = Object.values(result.errors || {}).flat();
                SmartPoultry.notify({type:'warning',message:errors.map(error=>error.message).join('\n') || result.error || 'Unable to save this branch.'});
                return;
            }
            revision++;searchController?.abort();
            await closeSavedForm(form);
            updateList(result);
            if (form.matches('.farm-address-form')) {
                document.getElementById('farmAddressWarning')?.remove();
                document.getElementById('farmAddressDescription').textContent = 'Manage the saved address for your main farm.';
            }
            if (form.id === 'addBranchForm') form.reset();
            const url = new URL(location.href);
            syncFilters(url, result);
            history.replaceState(null,'',url);
            SmartPoultry.notify({type:'success',title:result.message,message:'Your farm branch list has been updated.'});
            if (result.location) updateLocation(result.location, form.elements.csrfmiddlewaretoken.value);
            if (result.removed_location) farmLocationUpdates.send(result.removed_location);
        } catch (_) {
            SmartPoultry.notify({type:'error',title:'Connection Error!',message:'The result could not be confirmed. Check your branch list before retrying.'});
        } finally {pending.delete(form);buttons.forEach(button=>button.disabled=false);}
    });
    async function updateLocation(entry, csrf) {
        const sequence = ++lookupSequence;
        farmLocationUpdates.send(entry.key, entry.auto_lookup);
        if (!entry.auto_lookup) {
            lookupStatus.textContent = entry.confirmed || entry.match ? '' : 'Pin not placed. Open Farm Locations to retry or place it manually.';
            return;
        }
        lookupStatus.textContent = 'Locating address…';
        try {
            const result = await farmLocationUpdates.lookup(entry, csrf, true);
            if (sequence === lookupSequence) lookupStatus.textContent = result.confirmed ? 'Location saved.'
                : result.match ? 'Suggested pin ready. Confirm location in Farm Locations.' : 'Pin not placed. Open Farm Locations to retry or place it manually.';
        } catch (_) {
            if (sequence === lookupSequence) lookupStatus.textContent = 'Pin not placed. Open Farm Locations to retry or place it manually.';
        } finally {
            farmLocationUpdates.send(entry.key);
        }
    }
    function syncFilters(url, result) {
        for (const [name, value] of [['q', result.query], ['status', result.status_filter]]) {
            if (value) url.searchParams.set(name, value);
            else url.searchParams.delete(name);
        }
    }
    search.addEventListener('submit',async event => {
        event.preventDefault();
        const current = ++revision;
        list.inert = true;
        searchController?.abort();searchController=new AbortController();
        const url = new URL(location.href);
        syncFilters(url, {query: search.elements.q.value, status_filter: search.elements.status.value});
        try {
            const response=await fetch(url,{headers:{'Accept':'application/json'},signal:searchController.signal});
            if (!response.ok || response.redirected || !response.headers.get('content-type')?.includes('application/json')) throw new Error();
            const result=await response.json();
            if (revision === current) {updateList(result);syncFilters(url, result);history.replaceState(null,'',url);}
        } catch (error) {
            if(error.name!=='AbortError') SmartPoultry.notify({type:'error',title:'Connection Error!',message:'Unable to search branches. Please try again.'});
        } finally { if (revision === current) list.inert = false; }
    });
    search.elements.status.addEventListener('change', () => search.requestSubmit());
    const initiallyOpen=document.getElementById('openBranchModal');
    if(initiallyOpen) bootstrap.Modal.getOrCreateInstance(document.getElementById(initiallyOpen.dataset.modalId)).show();
    const locationKey = new URLSearchParams(window.location.search).get('location');
    const details = locationKey && document.getElementById(`location-${locationKey}`)?.dataset.detailsModal;
    if (!initiallyOpen && details) bootstrap.Modal.getOrCreateInstance(document.getElementById(details)).show();
})();
