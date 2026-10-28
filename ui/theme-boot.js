/* انتخاب پوسته پیش از نخستین رنگ‌آمیزی (رفع FOUC تم).
   CSP پنل «script-src 'self'» است و اجازهٔ اسکریپت درون‌خطی نمی‌دهد؛ برای همین این بوت‌استرپ
   یک فایل خارجی هم‌مبدا است که در <head> و قبل از admin.css به‌صورت سنکرون اجرا می‌شود.
   ترتیب انتخاب تم: مقدار ذخیره‌شدهٔ کاربر ← وگرنه ترجیح سیستم (prefers-color-scheme). */
(function () {
  var t = null;
  try { t = localStorage.getItem('admin-theme'); } catch (_) { /* دسترسی به حافظه در دسترس نیست */ }
  if (t !== 'light' && t !== 'dark') {
    t = window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark';
  }
  document.documentElement.setAttribute('data-theme', t);
})();
