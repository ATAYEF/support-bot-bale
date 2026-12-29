/* پوستهٔ صفحهٔ ورود را مثل خود پنل (ذخیره‌شده در مرورگر یا تنظیم سیستم) می‌گذارد. */
(function () {
  var root = document.documentElement;
  try {
    var saved = localStorage.getItem('admin-theme');
    if (saved) root.dataset.theme = saved;
    else if (window.matchMedia('(prefers-color-scheme: light)').matches) root.dataset.theme = 'light';
  } catch (e) { /* ذخیره‌سازی در دسترس نیست */ }
})();
