export function listProducts(db) {
  return db.prepare("SELECT id, name, stock FROM products ORDER BY name").all();
}

export function takeOut(db, id, count) {
  if (!Number.isInteger(count) || count < 1) return false;
  const taken = db.prepare("UPDATE products SET stock = stock - ? WHERE id = ? AND stock >= ?").run(count, id, count);
  return taken.changes === 1;
}
