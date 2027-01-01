export async function listProducts(pool) {
  return (await pool.query("SELECT id, name, stock FROM products ORDER BY name")).rows;
}

export async function takeOut(pool, id, count) {
  if (!Number.isInteger(count) || count < 1) return false;
  const client = await pool.connect();
  try {
    await client.query("BEGIN");
    const { rows } = await client.query("SELECT stock FROM products WHERE id = $1 FOR UPDATE", [id]);
    const enough = rows.length === 1 && rows[0].stock >= count;
    if (enough) await client.query("UPDATE products SET stock = $1 WHERE id = $2", [rows[0].stock - count, id]);
    await client.query("COMMIT");
    return enough;
  } catch (error) {
    await client.query("ROLLBACK");
    throw error;
  } finally {
    client.release();
  }
}
