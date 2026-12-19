/**
 * Bot API adapters — one file, one shape, two hosts.
 *
 * Bale and Telegram both speak the Telegram-shaped Bot API; only the base URL
 * differs. Every call is POST with a JSON body: the Python bot learned the hard
 * way that a GET carrying JSON makes the API silently ignore chat_id and text.
 * Every call also has an AbortSignal timeout, so one hung provider cannot hold
 * a Worker request until the platform kills it and starve the other provider.
 */

const APIS = {
  bale: "https://tapi.bale.ai/bot",
  telegram: "https://api.telegram.org/bot",
};
const TIMEOUT_MS = 12000;

function urlFor(name, token, method) {
  const base = APIS[name];
  if (!base) throw new Error(`unknown adapter: ${name}`);
  if (!token) throw new Error(`${name}: token is empty`);
  return `${base}${token}/${method}`;
}

/** Returns the API's `result` for Bot API calls. Never throws for a transport failure. */
export async function callBotApi(name, token, method, payload = {}) {
  try {
    const response = await fetch(urlFor(name, token, method), {
      method: "POST",
      headers: { "content-type": "application/json", accept: "application/json" },
      body: JSON.stringify(payload),
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
    const data = await response.json();
    // Bot APIs answer HTTP 200 with ok:false for most logical errors; parse
    // those too so callers see the real reason instead of a generic failure.
    if (data && typeof data === "object") {
      if (!data.ok) return { ok: false, error: data.description || `HTTP ${response.status}` };
      return { ok: true, result: data.result };
    }
    return { ok: false, error: `HTTP ${response.status}: non-JSON reply` };
  } catch (error) {
    return { ok: false, error: String(error && error.message ? error.message : error) };
  }
}

export async function sendMessage(name, token, chatId, text, inlineKeyboard) {
  if (!chatId || !text) return false;
  const payload = { chat_id: chatId, text };
  if (inlineKeyboard && inlineKeyboard.length) {
    payload.reply_markup = { inline_keyboard: inlineKeyboard };
  }
  const result = await callBotApi(name, token, "sendMessage", payload);
  if (!result.ok) console.warn(`${name}: sendMessage failed: ${result.error}`);
  return result.ok;
}

/**
 * Edit a bot message in place (menu navigation). Falls back to sendMessage in
 * the caller when the API refuses the edit (message too old, no text, ...).
 * "message is not modified" means the user tapped the button they are on —
 * treat it as success so no duplicate message is posted.
 */
export async function editMessage(name, token, chatId, messageId, text, inlineKeyboard) {
  if (!chatId || !messageId || !text) return false;
  const payload = { chat_id: chatId, message_id: messageId, text };
  if (inlineKeyboard && inlineKeyboard.length) {
    payload.reply_markup = { inline_keyboard: inlineKeyboard };
  }
  const result = await callBotApi(name, token, "editMessageText", payload);
  if (result.ok) return true;
  if (/message is not modified/i.test(String(result.error || ""))) return true;
  return false;
}

/** Normalise a Bale/Telegram update into one shape; mirrors parse_update(). */
export function parseUpdate(name, update) {
  if (!update || typeof update !== "object") return null;
  const updateId = update.update_id;
  const callback = update.callback_query;
  if (callback) {
    const message = callback.message || {};
    return {
      adapter: name,
      chatId: String((message.chat || {}).id || ""),
      userId: (callback.from || {}).id,
      updateId,
      isCallback: true,
      callbackId: String(callback.id || ""),
      callbackData: String(callback.data || ""),
      callbackMessageId: message.message_id,
      text: "",
    };
  }
  const inline = update.inline_query;
  if (inline) {
    return {
      adapter: name,
      chatId: "",
      userId: (inline.from || {}).id,
      updateId,
      isInline: true,
      inlineQueryId: String(inline.id || ""),
      inlineQuery: String(inline.query || ""),
      text: "",
    };
  }
  const message = update.message || update.edited_message;
  if (!message) return null;
  const webApp = message.web_app_data || {};
  return {
    adapter: name,
    chatId: String((message.chat || {}).id || ""),
    userId: (message.from || {}).id,
    updateId,
    text: String(message.text || ""),
    webAppData: String(webApp.data || ""),
    initData: String(webApp.init_data || ""),
  };
}

export function keyboardButton(label, url) {
  return { text: label, web_app: { url } };
}
