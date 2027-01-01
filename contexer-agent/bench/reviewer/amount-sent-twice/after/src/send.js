export async function send(path, body, headers = {}) {
  for (let attempt = 1; ; attempt++) {
    try {
      const response = await fetch(path, { method: "POST", headers: { "content-type": "application/json", ...headers }, body: JSON.stringify(body) });
      if (!response.ok) return { error: (await response.json()).error };
      return await response.json();
    } catch (error) {
      if (attempt === 3) throw error; // the connection was lost
    }
  }
}
