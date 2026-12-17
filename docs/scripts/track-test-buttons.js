// Reports clicks on the problem pages' "✔ Test" buttons (inside .pdiv) to
// Matomo. One listener on the document serves every page of a visit,
// including those instant navigation swaps in without DOMContentLoaded.
document.addEventListener('click', event => {
  const button = event.target.closest?.('.pdiv button.md-button--primary');
  if (button && window._paq) {
    const pageTitle = document.title || '';
    const pagePath = window.location.pathname || '';
    const label = `${pageTitle} (${pagePath})`;
    _paq.push(['trackEvent', 'APL Quest Example', 'Click', label]);
  }
});
