/**
 * Workflow file management: upload, view/edit, rename, download and delete the
 * ComfyUI API-format JSON files in the workflows folder.
 *
 * Mutations are admin-only; everyone else gets a read-only list so they can
 * still inspect what the Generate tab runs.
 */

import { api, errorText } from "../api";
import {
  confirmDialog,
  emptyState,
  escapeHtml,
  formatTimestamp,
  icon,
  openModal,
  queryElement,
  setButtonBusy,
  toast,
} from "../ui";
import type {
  RenderContext,
  WorkflowFile,
  WorkflowJsonResponse,
  WorkflowListResponse,
} from "../types";

interface WorkflowMutationResponse {
  status?: string;
  workflow?: WorkflowFile;
  name?: string;
  warnings?: string[];
}

function formatSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return "";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function modifiedLabel(seconds: number): string {
  const label = formatTimestamp(seconds * 1000);
  return label ? `Modified ${label}` : "";
}

function warningSuffix(warnings?: string[]): string {
  if (!warnings?.length) return "";
  return ` ${warnings.length} workspace ${
    warnings.length === 1 ? "entry" : "entries"
  } could not be updated.`;
}

function jsonUrl(name: string): string {
  return `/api/workflows/${encodeURIComponent(name)}/json`;
}

export async function renderWorkflows(
  root: HTMLElement,
  ctx: RenderContext,
): Promise<() => void> {
  const isAdmin = Boolean(ctx.boot?.user?.is_admin);
  let workflows: WorkflowFile[] = [];
  let defaultWorkflow: string | null = null;
  let loading = false;

  root.innerHTML = `
    <div class="space-y-5">
      <div class="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 class="text-lg font-semibold tracking-tight text-slate-100">Workflow files</h2>
          <p class="mt-0.5 text-xs text-slate-500" data-count>Loading workflows...</p>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <input type="file" accept=".json,application/json" class="sr-only" data-upload-input />
          ${isAdmin ? `<button class="btn-primary btn-xs" data-upload>${icon("upload", "h-4 w-4")} Upload</button>` : ""}
          <button class="btn-secondary btn-xs" data-refresh>${icon("refresh", "h-4 w-4")} Refresh</button>
        </div>
      </div>
      <div class="rounded-xl border border-subtle bg-raised p-4 text-xs leading-5 text-slate-500">
        Workflows are ComfyUI <span class="font-mono">API-format</span> JSON files.
        In ComfyUI enable the developer options and use
        <span class="font-medium text-slate-300">Save (API Format)</span>, then upload
        that file here. A UI-format workflow (with <span class="font-mono">nodes</span>
        and <span class="font-mono">links</span>) is rejected.
      </div>
      <div data-list></div>
    </div>
  `;

  const list = queryElement<HTMLElement>(root, "[data-list]");
  const count = queryElement<HTMLElement>(root, "[data-count]");
  const refreshButton = queryElement<HTMLButtonElement>(root, "[data-refresh]");
  const uploadInput = queryElement<HTMLInputElement>(root, "[data-upload-input]");
  const uploadButton = root.querySelector<HTMLButtonElement>("[data-upload]");

  function actions(item: WorkflowFile, index: number): string {
    if (!isAdmin) {
      return `<button class="btn-secondary btn-xs" data-view="${index}">${icon("info", "h-3.5 w-3.5")} View</button>`;
    }
    return `
      <button class="btn-secondary btn-xs" data-edit="${index}">${icon("pencil", "h-3.5 w-3.5")} Edit</button>
      <button class="btn-ghost btn-xs" data-rename="${index}">Rename</button>
      <button class="btn-danger btn-xs" data-delete="${index}">${icon("trash", "h-3.5 w-3.5")} Delete</button>
    `;
  }

  function row(item: WorkflowFile, index: number): string {
    const isDefault = item.name === defaultWorkflow;
    const meta = [formatSize(item.size), modifiedLabel(item.modified)]
      .filter(Boolean)
      .join(" \u00b7 ");
    return `
      <div class="card-soft flex flex-col gap-3 p-4 sm:flex-row sm:items-center">
        <span class="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-sky-500/10 text-sky-300">${icon("folder", "h-5 w-5")}</span>
        <div class="min-w-0 flex-1">
          <div class="flex flex-wrap items-center gap-2">
            <p class="truncate text-sm font-medium text-slate-200">${escapeHtml(item.label)}</p>
            ${isDefault ? `<span class="chip">Default</span>` : ""}
          </div>
          <p class="truncate font-mono text-[11px] text-slate-500">${escapeHtml(item.name)}</p>
          <p class="mt-1 text-[11px] text-slate-500">${escapeHtml(meta)}</p>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <button class="btn-ghost btn-xs" data-download="${index}">${icon("download", "h-3.5 w-3.5")} Download</button>
          ${actions(item, index)}
        </div>
      </div>
    `;
  }

  function wire(): void {
    list.querySelectorAll<HTMLButtonElement>("[data-view]").forEach((button) => {
      button.addEventListener("click", () => {
        const item = workflows[Number(button.dataset.view)];
        if (item) void openJson(item, false);
      });
    });
    list.querySelectorAll<HTMLButtonElement>("[data-edit]").forEach((button) => {
      button.addEventListener("click", () => {
        const item = workflows[Number(button.dataset.edit)];
        if (item) void openJson(item, true);
      });
    });
    list.querySelectorAll<HTMLButtonElement>("[data-rename]").forEach((button) => {
      button.addEventListener("click", () => {
        const item = workflows[Number(button.dataset.rename)];
        if (item) openRename(item);
      });
    });
    list.querySelectorAll<HTMLButtonElement>("[data-delete]").forEach((button) => {
      button.addEventListener("click", () => {
        const item = workflows[Number(button.dataset.delete)];
        if (item) void deleteWorkflow(item);
      });
    });
    list.querySelectorAll<HTMLButtonElement>("[data-download]").forEach((button) => {
      button.addEventListener("click", () => {
        const item = workflows[Number(button.dataset.download)];
        if (item) void download(item);
      });
    });
  }

  function render(): void {
    count.textContent = `${workflows.length} workflow${
      workflows.length === 1 ? "" : "s"
    } in the workflows folder`;
    if (!workflows.length) {
      list.innerHTML = `<div class="card">${emptyState(
        "No workflows yet",
        isAdmin
          ? "Upload a ComfyUI API-format workflow JSON file to get started."
          : "No workflow files are installed.",
        "folder",
      )}</div>`;
      return;
    }
    list.innerHTML = `<div class="space-y-3">${workflows
      .map((item, index) => row(item, index))
      .join("")}</div>`;
    wire();
  }

  async function load(): Promise<void> {
    if (loading) return;
    loading = true;
    refreshButton.disabled = true;
    refreshButton.innerHTML = `${icon("refresh", "h-4 w-4")} Loading`;
    try {
      const data = await api<WorkflowListResponse>("/api/workflows");
      workflows = data?.workflows || [];
      defaultWorkflow = data?.default_workflow || null;
      render();
    } catch (error) {
      count.textContent = "Could not load workflows";
      list.innerHTML = `<div class="card p-6 text-center">
        <div class="mx-auto mb-3 flex h-12 w-12 items-center justify-center rounded-2xl bg-rose-500/10 text-rose-300">${icon("alert", "h-6 w-6")}</div>
        <p class="text-sm font-semibold text-slate-100">Could not load workflows</p>
        <p class="mt-1 whitespace-pre-wrap text-xs leading-5 text-slate-400">${escapeHtml(errorText(error))}</p>
      </div>`;
    } finally {
      loading = false;
      refreshButton.disabled = false;
      refreshButton.innerHTML = `${icon("refresh", "h-4 w-4")} Refresh`;
    }
  }

  async function refreshAll(): Promise<void> {
    await load();
    try {
      await ctx.refreshBootstrap();
    } catch {
      // The workflow list is already current; the Generate tab will pick up
      // the new bootstrap on its next visit.
    }
  }

  async function openJson(item: WorkflowFile, editable: boolean): Promise<void> {
    let data: WorkflowJsonResponse;
    try {
      data = await api<WorkflowJsonResponse>(jsonUrl(item.name));
    } catch (error) {
      toast(errorText(error), "error");
      return;
    }

    const modal = openModal({
      title: editable ? "Edit workflow" : "View workflow",
      subtitle: item.name,
      size: "lg",
      content: `<div class="space-y-3">
        <div class="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-500">
          <span>${formatSize(data.size)} &middot; ${escapeHtml(modifiedLabel(data.modified))}</span>
          <span data-json-status class="font-medium ${editable ? "text-emerald-300" : "text-slate-500"}">${editable ? "Valid JSON" : "Read-only"}</span>
        </div>
        <textarea class="textarea min-h-[42vh] font-mono text-xs leading-5" spellcheck="false" data-json ${editable ? "" : "readonly"}>${escapeHtml(data.text)}</textarea>
        ${editable ? `<p class="text-[11px] leading-5 text-slate-500">Saving validates the JSON and rewrites the file with two-space indentation. Every node needs a <span class="font-mono">class_type</span> and an <span class="font-mono">inputs</span> object.</p>` : ""}
      </div>`,
      footer: editable
        ? `<button class="btn-secondary" data-cancel>Cancel</button><button class="btn-primary" data-save>${icon("save", "h-4 w-4")} Save</button>`
        : `<button class="btn-secondary" data-close>Close</button>`,
    });

    const textarea = queryElement<HTMLTextAreaElement>(
      modal.body,
      "[data-json]",
    );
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
          const result = await api<WorkflowMutationResponse>(
            jsonUrl(item.name),
            {
              method: "PUT",
              body: { text: textarea.value, modified: data.modified },
            },
          );
          toast(result?.status || "Workflow saved.", "success");
          modal.close();
          await refreshAll();
        } catch (error) {
          toast(errorText(error), "error");
        } finally {
          setButtonBusy(save, false);
        }
      })();
    });
  }

  function openRename(item: WorkflowFile): void {
    const modal = openModal({
      title: "Rename workflow",
      subtitle: item.name,
      content: `<label class="block text-xs font-medium text-slate-400" for="workflow-rename">New file name</label>
        <input id="workflow-rename" class="input mt-2 w-full font-mono text-xs" data-name value="${escapeHtml(item.name)}" />
        <p class="mt-2 text-[11px] leading-5 text-slate-500">A .json extension is added automatically. Saved input selections, presets and notes are moved to the new name.</p>`,
      footer: `<button class="btn-secondary" data-cancel>Cancel</button><button class="btn-primary" data-submit>Rename</button>`,
    });

    const input = queryElement<HTMLInputElement>(modal.body, "[data-name]");
    const submit = queryElement<HTMLButtonElement>(modal.element, "[data-submit]");

    const run = async (): Promise<void> => {
      const name = input.value.trim();
      if (!name) {
        input.focus();
        return;
      }
      setButtonBusy(submit, true, "Renaming...");
      try {
        const result = await api<WorkflowMutationResponse>(
          `/api/workflows/${encodeURIComponent(item.name)}/rename`,
          { method: "POST", body: { name } },
        );
        const warnings = result?.warnings || [];
        toast(
          `${result?.status || "Workflow renamed."}${warningSuffix(warnings)}`,
          warnings.length ? "warning" : "success",
        );
        modal.close();
        await refreshAll();
      } catch (error) {
        toast(errorText(error), "error");
      } finally {
        setButtonBusy(submit, false);
      }
    };

    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        void run();
      }
    });
    modal.element
      .querySelector("[data-cancel]")
      ?.addEventListener("click", () => modal.close());
    submit.addEventListener("click", () => void run());
    input.focus();
    input.select();
  }

  async function deleteWorkflow(item: WorkflowFile): Promise<void> {
    const okay = await confirmDialog(
      `Delete ${item.name}? This permanently removes the workflow file, plus any saved input selections, presets and notes for it. This cannot be undone.`,
      {
        title: "Delete workflow?",
        confirmLabel: "Delete",
        danger: true,
      },
    );
    if (!okay) return;
    try {
      const result = await api<WorkflowMutationResponse>(
        `/api/workflows/${encodeURIComponent(item.name)}`,
        { method: "DELETE" },
      );
      const warnings = result?.warnings || [];
      toast(
        `${result?.status || "Workflow deleted."}${warningSuffix(warnings)}`,
        warnings.length ? "warning" : "success",
      );
      await refreshAll();
    } catch (error) {
      toast(errorText(error), "error");
    }
  }

  async function download(item: WorkflowFile): Promise<void> {
    try {
      const data = await api<WorkflowJsonResponse>(jsonUrl(item.name));
      const blob = new Blob([data.text], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = item.name;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
    } catch (error) {
      toast(errorText(error), "error");
    }
  }

  function openUpload(file: File): void {
    if (!isAdmin) return;
    const modal = openModal({
      title: "Upload workflow",
      subtitle: file.name || "workflow.json",
      content: `<label class="block text-xs font-medium text-slate-400" for="workflow-upload-name">File name</label>
        <input id="workflow-upload-name" class="input mt-2 w-full font-mono text-xs" data-name value="${escapeHtml(file.name || "workflow.json")}" />
        <p class="mt-2 text-[11px] leading-5 text-slate-500">A .json extension is added automatically. Upload a ComfyUI API-format export; the file is limited to ${formatSize(2 * 1024 * 1024)}.</p>`,
      footer: `<button class="btn-secondary" data-cancel>Cancel</button><button class="btn-primary" data-submit>${icon("upload", "h-4 w-4")} Upload</button>`,
    });

    const input = queryElement<HTMLInputElement>(modal.body, "[data-name]");
    const submit = queryElement<HTMLButtonElement>(modal.element, "[data-submit]");

    const run = async (): Promise<void> => {
      const name = input.value.trim();
      if (!name) {
        input.focus();
        return;
      }
      const form = new FormData();
      form.append("file", file, file.name || "workflow.json");
      form.append("name", name);
      setButtonBusy(submit, true, "Uploading...");
      try {
        const result = await api<WorkflowMutationResponse>("/api/workflows", {
          method: "POST",
          body: form,
        });
        toast(result?.status || "Workflow uploaded.", "success");
        modal.close();
        await refreshAll();
      } catch (error) {
        toast(errorText(error), "error");
      } finally {
        setButtonBusy(submit, false);
      }
    };

    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        void run();
      }
    });
    modal.element
      .querySelector("[data-cancel]")
      ?.addEventListener("click", () => modal.close());
    submit.addEventListener("click", () => void run());
    input.focus();
    const stem = input.value.toLowerCase().endsWith(".json")
      ? input.value.slice(0, -5)
      : input.value;
    input.setSelectionRange(0, stem.length);
  }

  refreshButton.addEventListener("click", () => void load());
  uploadButton?.addEventListener("click", () => uploadInput.click());
  uploadInput.addEventListener("change", () => {
    const file = uploadInput.files?.[0];
    uploadInput.value = "";
    if (file) openUpload(file);
  });

  await load();
  return () => {};
}
