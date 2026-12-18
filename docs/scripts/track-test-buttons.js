// Reports clicks on the problem pages' Test buttons (inside .pdiv) to
// Matomo. One listener on the document serves every page of a visit: this
// script loads outside the content that instant navigation replaces, so it
// runs once per full page load, and pages swapped in later fire no
// DOMContentLoaded.
document.addEventListener('click', event => {
  const button = event.target.closest?.('.pdiv button.md-button--primary');
  if (button && window._paq) {
    const pageTitle = document.title || '';
    const pagePath = window.location.pathname || '';
    const label = `${pageTitle} (${pagePath})`;
    _paq.push(['trackEvent', 'APL Quest Example', 'Click', label]);
  }
});
