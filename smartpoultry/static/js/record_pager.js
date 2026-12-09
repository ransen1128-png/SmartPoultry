function createRecordPager(id, renderRows) {
    const pageSize = 50;
    const nav = document.getElementById(id);
    const previous = nav.querySelector('[data-previous-page]');
    const next = nav.querySelector('[data-next-page]');
    const status = nav.querySelector('[data-page-status]');
    let records = [];
    let page = 1;

    function render() {
        const pageCount = Math.max(1, Math.ceil(records.length / pageSize));
        page = Math.min(Math.max(page, 1), pageCount);
        const start = (page - 1) * pageSize;
        renderRows(records.slice(start, start + pageSize));
        status.textContent = 'Page ' + page + ' of ' + pageCount;
        previous.disabled = page === 1;
        next.disabled = page === pageCount;
    }

    previous.addEventListener('click', () => {
        page -= 1;
        render();
    });
    next.addEventListener('click', () => {
        page += 1;
        render();
    });

    return function setRecords(updatedRecords, resetPage = false) {
        records = updatedRecords;
        if (resetPage) page = 1;
        render();
    };
}

const tablePagers = new WeakMap();

function paginateTableRows(bodyId, resetPage = false) {
    const body = document.getElementById(bodyId);
    if (!body) return;
    let setRows = tablePagers.get(body);
    if (!setRows) {
        setRows = createRecordPager(bodyId + 'Pager', rows => body.replaceChildren(...rows));
        tablePagers.set(body, setRows);
    }
    setRows(Array.from(body.rows), resetPage);
}
