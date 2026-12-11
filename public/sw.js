self.addEventListener("push", event => {
  let data = {};
  try { data = event.data.json(); } catch { data = {title:"New tender alert",body:event.data?.text()||"A matching tender was found."}; }
  event.waitUntil(self.registration.showNotification(data.title || "Chitlapakkam Tender Alert", {
    body:data.body || "A new matching tender was discovered.",
    icon:"/icon-192.svg", badge:"/icon-192.svg", data:{url:data.url || "/"}
  }));
});
self.addEventListener("notificationclick", event => {
  event.notification.close();
  event.waitUntil(clients.openWindow(event.notification.data?.url || "/"));
});