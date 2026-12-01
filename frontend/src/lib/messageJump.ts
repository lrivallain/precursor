import { createContext } from "react";
import { Emitter } from "./externalStore";

/**
 * Tells the discussions of one workspace to retry their message jump (an
 * in-app message link was followed again). The app shell turns the
 * `precursor:message-jump` window event into an emit on the active workspace's
 * emitter, so a hidden workspace never jumps. Outside a workspace nothing emits.
 */
export const MessageJumpContext = createContext<Emitter>(new Emitter());
