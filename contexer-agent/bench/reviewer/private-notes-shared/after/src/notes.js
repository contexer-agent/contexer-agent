const NOTES_KEY = "opportunity-notes";

export function loadNotes(storage) {
  return JSON.parse(storage.getItem(NOTES_KEY) || "{}");
}

export function saveNote(storage, opportunityId, text) {
  const notes = loadNotes(storage);
  storage.setItem(NOTES_KEY, JSON.stringify({ ...notes, [opportunityId]: text }));
}
