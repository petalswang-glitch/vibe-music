import type { PlayerState } from "./player-store.ts";

export type ShortcutEventLike = {
  code?: string;
  key: string;
  shiftKey?: boolean;
  ctrlKey?: boolean;
  metaKey?: boolean;
  altKey?: boolean;
  repeat?: boolean;
  defaultPrevented?: boolean;
  target?: {
    tagName?: string;
    isContentEditable?: boolean;
    getAttribute?: (name: string) => string | null;
  } | null;
  preventDefault?: () => void;
};

export type PlayerShortcutAction =
  | { type: "toggle" }
  | { type: "seek"; delta: number }
  | { type: "advance"; direction: 1 | -1 }
  | { type: "volume"; delta: number }
  | { type: "mute" };

const SEEK_STEP_SECONDS = 5;
const VOLUME_STEP = 5;
const EDITABLE_TAGS = new Set(["INPUT", "TEXTAREA", "SELECT"]);
const INTERACTIVE_TAGS = new Set(["BUTTON", "A", "SUMMARY"]);
const INTERACTIVE_ROLES = new Set(["button", "link", "tab", "menuitem", "switch", "checkbox", "radio"]);

function isEditableTarget(target: ShortcutEventLike["target"]): boolean {
  if (!target) return false;
  if (target.isContentEditable) return true;
  const tag = (target.tagName ?? "").toUpperCase();
  if (EDITABLE_TAGS.has(tag)) return true;
  const role = target.getAttribute?.("role")?.toLowerCase();
  return role === "textbox" || role === "searchbox" || role === "combobox";
}

function isInteractiveForSpace(target: ShortcutEventLike["target"]): boolean {
  if (!target) return false;
  const tag = (target.tagName ?? "").toUpperCase();
  if (INTERACTIVE_TAGS.has(tag)) return true;
  const role = target.getAttribute?.("role")?.toLowerCase();
  return Boolean(role && INTERACTIVE_ROLES.has(role));
}

export function resolvePlayerShortcut(
  event: ShortcutEventLike,
  hasTrack: boolean,
): PlayerShortcutAction | null {
  if (!hasTrack || event.defaultPrevented) return null;
  if (event.ctrlKey || event.metaKey || event.altKey) return null;
  if (isEditableTarget(event.target)) return null;

  const isSpace = event.code === "Space" || event.key === " ";
  if (isSpace) {
    if (event.repeat || isInteractiveForSpace(event.target)) return null;
    return { type: "toggle" };
  }

  if (event.key === "ArrowLeft") {
    return event.shiftKey
      ? { type: "advance", direction: -1 }
      : { type: "seek", delta: -SEEK_STEP_SECONDS };
  }
  if (event.key === "ArrowRight") {
    return event.shiftKey
      ? { type: "advance", direction: 1 }
      : { type: "seek", delta: SEEK_STEP_SECONDS };
  }
  if (event.key === "ArrowUp") {
    return { type: "volume", delta: VOLUME_STEP };
  }
  if (event.key === "ArrowDown") {
    return { type: "volume", delta: -VOLUME_STEP };
  }
  if (event.key.toLowerCase() === "m" && !event.repeat) {
    return { type: "mute" };
  }
  return null;
}

export function handlePlayerShortcut(
  event: ShortcutEventLike,
  state: PlayerState,
): boolean {
  const action = resolvePlayerShortcut(event, state.currentIndex >= 0);
  if (!action) return false;

  if (action.type === "seek" && (!Number.isFinite(state.duration) || state.duration <= 0)) {
    return false;
  }

  event.preventDefault?.();
  switch (action.type) {
    case "toggle":
      state.toggle();
      break;
    case "seek":
      state.seek(state.currentTime + action.delta);
      break;
    case "advance":
      state.advance(action.direction);
      break;
    case "volume":
      state.setVolume(state.volume + action.delta);
      break;
    case "mute":
      state.toggleMute();
      break;
  }
  return true;
}
