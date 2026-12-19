/**
 * SACE Telegram bot — its own Worker, KV namespace and secrets.
 * The shared engine holds no messenger-specific state; Telegram is the only
 * adapter this deployment can ever talk to.
 */
import { createBot } from "../../../shared/engine.js";

export default createBot("telegram");
