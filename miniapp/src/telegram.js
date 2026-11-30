export function connectTelegram(onReady) {
  if (window.Telegram?.WebApp) {
    onReady(window.Telegram.WebApp);
    return;
  }
  // Browser previews work offline; only the Telegram client needs the official JS bridge.
  const launch = new URLSearchParams(location.hash.slice(1));
  if (!['tgWebAppPlatform', 'tgWebAppVersion', 'tgWebAppData'].some(key => launch.has(key))) return;
  const sdk = document.createElement('script');
  sdk.src = 'https://telegram.org/js/telegram-web-app.js?65';
  sdk.async = true;
  sdk.onload = () => {
    if (window.Telegram?.WebApp) onReady(window.Telegram.WebApp);
  };
  document.head.append(sdk);
}
