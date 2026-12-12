self.addEventListener("push", event => {
  let data = {};
  try { data = event.data.json(); } catch { data = {title:"New tender alert",body:event.data?.text()||"A matching tender was found."}; }
  event.waitUntil(self.registration.showNotification(data.title || "Chitlapakkam Tender Alert", {
    body:data.body || "A new matching tender was discovered.",
    icon:"/icon-192.svg",
    badge:"/notification-badge.svg",
    tag:"tender-alert-digest",
    renotify:false,
    data:{url:data.url || "/"}
  }));
});

self.addEventListener("message", event => {
  if (event.data?.type === "CLEAR_TENDER_NOTIFICATIONS") {
    event.waitUntil(self.registration.getNotifications().then(notifications => {
      notifications.forEach(notification => notification.close());
    }));
  }
});

self.addEventListener("notificationclick", event => {
  event.notification.close();
  const target = new URL(event.notification.data?.url || "/", self.location.origin).href;
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({type:"window", includeUncontrolled:true});
    for (const client of windows) {
      if ("focus" in client) {
        await client.focus();
        if ("navigate" in client && client.url !== target) await client.navigate(target);
        return;
      }
    }
    await self.clients.openWindow(target);
  })());
});
