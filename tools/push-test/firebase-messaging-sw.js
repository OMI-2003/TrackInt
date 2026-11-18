/* Shows CheqWorld push messages while the test page is closed or in the background.
   The public Firebase web config comes from the page (query string); no secrets here. */
importScripts("https://www.gstatic.com/firebasejs/10.12.2/firebase-app-compat.js");
importScripts("https://www.gstatic.com/firebasejs/10.12.2/firebase-messaging-compat.js");

const config = JSON.parse(new URL(self.location).searchParams.get("config") || "{}");
firebase.initializeApp(config);
firebase.messaging().onBackgroundMessage((payload) => {
  const d = payload.data || {};
  return self.registration.showNotification(d.title || "CheqWorld", {
    body: d.body || "", tag: d.id || d.kind, requireInteraction: d.kind === "fast_alert",
  });
});
