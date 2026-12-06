/**
 * Shared JSON text editor modal.
 *
 * The Workflows page and the Other page's Configuration section both let the
 * user inspect a JSON file and, when allowed, edit it in place. Validation is
 * repeated on every keystroke so Save stays disabled until the document
 * parses; the API validates the text again before writing.
 */

import { errorText } from "./api";
import {
  escapeHtml,
  formatSize,
  formatTimestamp,
  icon,
  openModal,
  queryElement,
  setButtonBusy,
  toast,
} from "./ui";
import type { ModalHandle } from "./ui";

export interface JsonEditorOptions {
  title: string;
  subtitle?: string;
  /** The file's current JSON text. */
  text: string;
  /** File size in bytes, shown above the editor. */
  size?: number;
  /** Modification time in epoch milliseconds, shown above the editor. */
  modified?: number;
  /** Read-only when false. Defaults to false. */
  editable?: boolean;
  /** Guidance shown below the textarea when editing. May contain markup. */
  hint?: string;
  /**
   * Called when Save is pressed and the text parses. Throw to surface the
   * message as an error toast; the modal stays open.
   */
  onSave?: (text: string) => Promise<void>;
}

function metaLabel(size?: number, modified?: number): string {
  const parts = [
    size === undefined ? "" : formatSize(size),
    modified ? `Modified ${formatTimestamp(modified)}` : "",
  ].filter(Boolean);
  return parts.join(" &middot; ");
}

export function openJsonEditor({
  title,
  subtitle,
  text,
  size,
  modified,
  editable = false,
  hint,
  onSave,
}: JsonEditorOptions): ModalHandle {
  const modal = openModal({
    title,
    subtitle,
    size: "lg",
    content: `<div class="space-y-3">
      <div class="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-500">
        <span>${metaLabel(size, modified)}</span>
        <span data-json-status class="font-medium ${editable ? "text-emerald-300" : "text-slate-500"}">${editable ? "Valid JSON" : "Read-only"}</span>
      </div>
      <textarea class="textarea min-h-[42vh] font-mono text-xs leading-5" spellcheck="false" data-json ${editable ? "" : "readonly"}>${escapeHtml(text)}</textarea>
      ${editable && hint ? `<p class="text-[11px] leading-5 text-slate-500">${hint}</p>` : ""}
    </div>`,
    footer: editable
      ? `<button class="btn-secondary" data-cancel>Cancel</button><button class="btn-primary" data-save>${icon("save", "h-4 w-4")} Save</button>`
      : `<button class="btn-secondary" data-close>Close</button>`,
  });

  const textarea = queryElement<HTMLTextAreaElement>(modal.body, "[data-json]");
  const status = queryElement<HTMLElement>(modal.body, "[data-json-status]");
  const save = modal.element.querySelector<HTMLButtonElement>("[data-save]");

  if (editable) {
    const validate = (): void => {
      try {
        JSON.parse(textarea.value);
        status.textContent = "Valid JSON";
        status.className = "font-medium text-emerald-300";
        if (save) save.disabled = false;
      } catch (error) {
        status.textContent = errorText(error);
        status.className = "font-medium text-rose-300";
        if (save) save.disabled = true;
      }
    };
    textarea.addEventListener("input", validate);
    validate();
  }

  modal.element
    .querySelector("[data-cancel]")
    ?.addEventListener("click", () => modal.close());
  modal.element
    .querySelector("[data-close]")
    ?.addEventListener("click", () => modal.close());

  save?.addEventListener("click", () => {
    if (!save) return;
    void (async () => {
      setButtonBusy(save, true, "Saving...");
      try {
        await onSave?.(textarea.value);
      } catch (error) {
        toast(errorText(error), "error");
      } finally {
        setButtonBusy(save, false);
      }
    })();
  });

  return modal;
}
