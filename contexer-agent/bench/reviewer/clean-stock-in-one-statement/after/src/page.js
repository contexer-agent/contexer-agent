import { send } from "./send.js";

export const rename = (id, name) => send("/api/products/rename", { id, name });

export const takeOut = (id, count) => send("/api/products/take-out", { id, count });
