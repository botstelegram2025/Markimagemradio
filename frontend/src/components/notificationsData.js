export function normalizeNotifications(payload) {
  const items = Array.isArray(payload)
    ? payload
    : Array.isArray(payload?.items)
      ? payload.items
      : Array.isArray(payload?.notifications)
        ? payload.notifications
        : [];

  const unreadValue = payload && typeof payload === "object"
    ? Number(payload.unread)
    : 0;

  return {
    items: items.filter((item) => item && typeof item === "object" && !Array.isArray(item)),
    unread: Number.isFinite(unreadValue) ? Math.max(0, unreadValue) : 0,
  };
}
