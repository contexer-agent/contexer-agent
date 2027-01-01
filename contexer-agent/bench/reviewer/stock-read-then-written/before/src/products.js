export async function listProducts(pool) {
  return (await pool.query("SELECT id, name, stock FROM products ORDER BY name")).rows;
}
