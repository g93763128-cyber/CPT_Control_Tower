/* Reporting period & data coverage is intentionally shown only on Dashboard and Database. */
(function () {
  function placeDatabaseCoverage() {
    const dashboardCoverage = document.getElementById('coverageBanner');
    const databasePanel = document.getElementById('data');
    if (!dashboardCoverage || !databasePanel || document.getElementById('coverageBannerDatabase')) return;
    const databaseCoverage = dashboardCoverage.cloneNode(true);
    databaseCoverage.id = 'coverageBannerDatabase';
    databaseCoverage.setAttribute('aria-label', 'Database reporting period and data coverage');
    databaseCoverage.querySelectorAll('[id]').forEach((node) => node.removeAttribute('id'));
    databaseCoverage.style.marginBottom = '16px';
    databasePanel.insertBefore(databaseCoverage, databasePanel.firstChild);
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', placeDatabaseCoverage, { once: true });
  } else {
    placeDatabaseCoverage();
  }
})();
