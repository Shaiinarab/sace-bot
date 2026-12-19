/**
 * SACE Bale bot — its own Worker, KV namespace and secrets.
 * The shared engine holds no messenger-specific state; Bale is the only
 * adapter this deployment can ever talk to.
 */
import { createBot } from "../../../shared/engine.js";

export default createBot("bale");
