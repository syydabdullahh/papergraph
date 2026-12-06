// Apply the saved preference before the shared stylesheet paints either page.
try {
  const root = document.documentElement;
  if (localStorage.getItem(root.dataset.themeKey) === "dark") root.dataset.theme = "dark";
} catch {
  // The default palette remains available when browser storage is restricted.
}
