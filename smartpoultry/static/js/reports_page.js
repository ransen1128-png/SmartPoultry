(() => {
    const getCookie = name => document.cookie.split(';').map(value => value.trim()).find(value => value.startsWith(name + '='))?.slice(name.length + 1) || '';
    const error = document.getElementById('generatedReportError');
    const filters = document.getElementById('branchReportFilters');
    const periods = [...document.querySelectorAll('[data-report-period]')];
    const reportDate = new Intl.DateTimeFormat(undefined, {timeZone: 'Asia/Manila'});
    const displayDate = value => reportDate.format(new Date(value));
    async function loadReports() {
        const reports = [];
        let url = '/api/reports/';
        while (url) {
            const response = await fetch(url, {spHandleErrors: false});
            if (!response.ok) throw new Error('Unable to load generated reports. Please try again.');
            const data = await response.json();
            reports.push(...(data.results || []));
            url = data.next;
        }
        const body = document.getElementById('reportsBody');
        body.replaceChildren();
        for (const report of reports) {
            const row = body.insertRow();
            [report.report_type.charAt(0).toUpperCase() + report.report_type.slice(1), report.title,
                report.branch_label || 'All branches',
                `${displayDate(report.start_date)} – ${displayDate(report.end_date)}`, displayDate(report.generated_at)]
                .forEach(value => row.insertCell().textContent = value);
            const excel = document.createElement('a');
            excel.className = 'btn btn-outline-primary btn-sm';
            excel.href = `/api/reports/${encodeURIComponent(report.id)}/download/`;
            excel.innerHTML = '<i class="bi bi-file-earmark-excel me-1" aria-hidden="true"></i>Download Excel';
            excel.setAttribute('aria-label', `Download ${report.title} as Excel`);
            const pdf = document.createElement('a');
            pdf.className = 'btn btn-outline-primary btn-sm ms-1';
            pdf.href = `/api/reports/${encodeURIComponent(report.id)}/download-pdf/`;
            pdf.textContent = 'Download PDF';
            pdf.setAttribute('aria-label', `Download ${report.title} as PDF`);
            row.insertCell().append(excel, pdf);
        }
        if (!reports.length) {
            const cell = body.insertRow().insertCell();
            cell.colSpan = 6; cell.textContent = 'No generated reports yet. Choose a period above to create one.';
        }
    }
    async function generateReport(type) {
        if (periods.some(button => button.disabled)) return;
        error.textContent = '';
        const payload = {report_type: type, branch: filters.elements.branch.value};
        if (type === 'monthly' || filters.elements.use_report_dates.checked) {
            const {start, end} = filters.elements;
            if (!filters.reportValidity()) return;
            if (end.value < start.value) {
                error.textContent = 'End date must be on or after the start date.';
                return;
            }
            payload.start_date = start.value;
            payload.end_date = end.value;
        }
        periods.forEach(button => button.disabled = true);
        try {
            const response = await fetch('/api/reports/generate/', {
                method: 'POST', headers: {'Content-Type': 'application/json', 'X-CSRFToken': getCookie('csrftoken')},
                body: JSON.stringify(payload),
            });
            if (!response.ok) throw new Error('Unable to generate report. Please try again.');
            await response.json();
            try { await loadReports(); }
            catch (_) { error.textContent = 'Your report was created, but the list could not refresh. Reload this page to view it.'; }
        } catch (_) {
            error.textContent = 'Unable to confirm report creation. Refresh the report list before trying again.';
        } finally {
            periods.forEach(button => button.disabled = false);
        }
    }
    periods.forEach(button => button.addEventListener('click', () => generateReport(button.dataset.reportPeriod)));
    document.addEventListener('DOMContentLoaded', () => loadReports().catch(() => {
        error.textContent = 'Unable to load generated reports. Please refresh and try again.';
    }));
})();
