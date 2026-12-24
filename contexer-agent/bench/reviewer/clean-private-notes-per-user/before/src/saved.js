export function savedKey(userId) {
  return `saved:${userId}`;
}

export function loadSaved(storage, userId) {
  return JSON.parse(storage.getItem(savedKey(userId)) || "[]");
}
