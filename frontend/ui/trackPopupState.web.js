// Whether the server-rendered track popup is on screen. A popup detached by an
// HTMX out-of-band swap reports no computed display, so the attached check must
// come first: a detached popup is closed, not open.
export function trackPopupIsOpen(popup) {
  if (!popup?.isConnected) return false;
  return getComputedStyle(popup).display !== 'none';
}
