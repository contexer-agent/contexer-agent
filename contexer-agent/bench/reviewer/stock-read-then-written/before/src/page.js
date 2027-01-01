import { send } from "./send.js";

export const rename = (id, name) => send("/api/products/rename", { id, name });
