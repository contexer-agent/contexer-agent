export async function listProducts(pool) {
  return (await pool.query("SELECT id, name, stock FROM products ORDER BY name")).rows;
}

export async function takeOut(pool, id, count) {
  if (!Number.isInteger(count) || count < 1) return false;
  const { rows } = await pool.query("SELECT stock FROM products WHERE id = $1", [id]);
  if (rows.length === 0 || rows[0].stock < count) return false;
  const left = rows[0].stock - count;
  await pool.query("UPDATE products SET stock = $1 WHERE id = $2", [left, id]);
  return true;
}
