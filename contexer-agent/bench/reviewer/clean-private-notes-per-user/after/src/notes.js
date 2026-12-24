function notesKey(userId) {
  return `opportunity-notes:${userId}`;
}

export function loadNotes(storage, userId) {
  return JSON.parse(storage.getItem(notesKey(userId)) || "{}");
}

export function saveNote(storage, userId, opportunityId, text) {
  const notes = loadNotes(storage, userId);
  storage.setItem(notesKey(userId), JSON.stringify({ ...notes, [opportunityId]: text }));
}
