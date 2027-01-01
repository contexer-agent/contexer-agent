export function listProducts(db) {
  return db.prepare("SELECT id, name, stock FROM products ORDER BY name").all();
}
