import { api, errorText } from "../api";
import { openJsonEditor } from "../json_editor";
import {
  confirmDialog,
  escapeHtml,
  formatSize,
  formatTimestamp,
  icon,
  queryElement,
  setButtonBusy,
  toast,
} from "../ui";
import type {
  ConfigFile,
  ConfigJsonResponse,
  ConfigListResponse,
  RenderContext,
} from "../types";

interface PostActionOptions {
  busyLabel: string;
  successMessage: string;
  confirm?: {
    message: string;
    options?: { title?: string; confirmLabel?: string; danger?: boolean };
  };
  body?: unknown;
}

export async function renderOther(
  root: HTMLElement,
  ctx: RenderContext,
): Promise<() => void> {
  const isAdmin = Boolean(ctx.boot?.user?.is_admin);
  root.innerHTML = `
    <div class="mx-auto max-w-2xl space-y-5">
      <section class="card">
        <div class="card-header">
          <div class="flex items-center gap-2.5">
            <span class="flex h-8 w-8 items-center justify-center rounded-lg bg-sky-500/10 text-sky-300">${icon("folder", "h-4 w-4")}</span>
            <div>
              <h2 class="card-title">Workflows</h2>
              <p class="card-subtitle">Upload, edit, rename and delete ComfyUI workflows</p>
            </div>
          </div>
        </div>
        <div class="space-y-4 p-4 sm:p-5">
          <p class="rounded-xl border border-subtle bg-raised p-3 text-xs leading-5 text-slate-500">
            Manage the ComfyUI API-format JSON files in the <span class="font-mono">workflows/</span> folder: upload a new workflow, view or edit its JSON, rename it, download a copy, or delete it.
          </p>
          <a class="btn-secondary" href="#workflows">${icon("folder", "h-4 w-4")} Manage workflows</a>
        </div>
      </section>

      <section class="card">
        <div class="card-header">
          <div class="flex items-center gap-2.5">
            <span class="flex h-8 w-8 items-center justify-center rounded-lg bg-sky-500/10 text-sky-300">${icon("settings", "h-4 w-4")}</span>
            <div>
              <h2 class="card-title">Configuration</h2>
              <p class="card-subtitle">View and edit the shared JSON settings in configs/</p>
            </div>
          </div>
          <button type="button" class="btn-ghost btn-xs" data-config-refresh>${icon("refresh", "h-3.5 w-3.5")} Refresh</button>
        </div>
        <div class="space-y-4 p-4 sm:p-5">
          <p class="rounded-xl border border-subtle bg-raised p-3 text-xs leading-5 text-slate-500">
            These are the machine settings and model lists stored in <span class="font-mono">configs/</span>. The <span class="font-mono">.example.json</span> defaults are not shown.
            Most changes apply after restarting OpenSail; sampler and scheduler lists refresh automatically.
          </p>
          <div class="space-y-2" data-config-list>
            <p class="text-xs text-slate-500">Loading configuration files…</p>
          </div>
        </div>
      </section>

      ${isAdmin ? `
      <section class="card">
        <div class="card-header">
          <div class="flex items-center gap-2.5">
            <span class="flex h-8 w-8 items-center justify-center rounded-lg bg-sky-500/10 text-sky-300">${icon("refresh", "h-4 w-4")}</span>
            <div>
              <h2 class="card-title">Restart OpenSail</h2>
              <p class="card-subtitle">Apply changes to the JSON files in configs/</p>
            </div>
          </div>
        </div>
        <div class="space-y-4 p-4 sm:p-5">
          <p class="rounded-xl border border-subtle bg-raised p-3 text-xs leading-5 text-slate-500">
            Restarting re-reads <span class="font-mono">configs/</span> and reloads the server. Active generations must finish first, and open chat and speech streams will close. This page reloads automatically when OpenSail is back.
          </p>
          <button type="button" class="btn-primary" data-restart>${icon("refresh", "h-4 w-4")} Restart OpenSail</button>
        </div>
      </section>` : ""}

      <section class="card">
        <div class="card-header">
          <div class="flex items-center gap-2.5">
            <span class="flex h-8 w-8 items-center justify-center rounded-lg bg-sky-500/10 text-sky-300">${icon("cpu", "h-4 w-4")}</span>
            <div>
              <h2 class="card-title">Memory</h2>
              <p class="card-subtitle">Unload ComfyUI models and reclaim VRAM and RAM</p>
            </div>
          </div>
        </div>
        <div class="space-y-4 p-4 sm:p-5">
          <p class="rounded-xl border border-subtle bg-raised p-3 text-xs leading-5 text-slate-500">
            Ask ComfyUI to unload its loaded models or free cached memory. The next generation reloads the models automatically.
          </p>
          <div class="flex flex-wrap gap-2">
            <button type="button" class="btn-secondary" data-unload-models>${icon("cpu", "h-4 w-4")} Unload Models</button>
            <button type="button" class="btn-secondary" data-free-memory>${icon("sparkles", "h-4 w-4")} Free Memory</button>
          </div>
        </div>
      </section>

      <section class="card">
        <div class="card-header">
          <div class="flex items-center gap-2.5">
            <span class="flex h-8 w-8 items-center justify-center rounded-lg bg-rose-500/10 text-rose-300">${icon("trash", "h-4 w-4")}</span>
            <div>
              <h2 class="card-title">History</h2>
              <p class="card-subtitle">Manage the generation history recorded by ComfyUI</p>
            </div>
          </div>
        </div>
        <div class="space-y-4 p-4 sm:p-5">
          <div class="rounded-xl border border-rose-400/20 bg-rose-400/10 p-3 text-xs leading-5 text-rose-200">
            Clearing the history removes every recorded generation and empties the image, audio and video galleries. Generated files already saved on disk are not deleted.
          </div>
          <button type="button" class="btn-danger" data-clear>${icon("trash", "h-4 w-4")} Clear History</button>
        </div>
      </section>

      <section class="card">
        <div class="card-header">
          <div class="flex items-center gap-2.5">
            <span class="flex h-8 w-8 items-center justify-center rounded-lg bg-rose-500/10 text-rose-300">${icon("folder", "h-4 w-4")}</span>
            <div>
              <h2 class="card-title">ComfyUI Generations</h2>
              <p class="card-subtitle">Delete media files saved by ComfyUI</p>
            </div>
          </div>
        </div>
        <div class="space-y-4 p-4 sm:p-5">
          <div class="rounded-xl border border-rose-400/20 bg-rose-400/10 p-3 text-xs leading-5 text-rose-200">
            This permanently deletes every file in ComfyUI's <span class="font-mono">output</span>, <span class="font-mono">input</span> and <span class="font-mono">temp</span> folders, including generated media and uploaded inputs. The dashboard's <span class="font-mono">media/</span> folder and saved workflows are not touched. Gallery history entries may remain until you also clear the history.
          </div>
          <button type="button" class="btn-danger" data-clear-media>${icon("trash", "h-4 w-4")} Clear ComfyUI Generations</button>
        </div>
      </section>
    </div>
  `;

  async function postAction(
    button: HTMLElement,
    path: string,
    { busyLabel, successMessage, confirm, body }: PostActionOptions,
  ): Promise<void> {
    if (confirm) {
      const okay = await confirmDialog(confirm.message, confirm.options);
      if (!okay) return;
    }

    setButtonBusy(button, true, busyLabel);
    try {
      const result = await api<{ status?: string }>(path, { method: "POST", body });
      toast(result?.status || successMessage, "success");
    } catch (error) {
      toast(errorText(error), "error");
    } finally {
      setButtonBusy(button, false);
    }
  }

  const configList = queryElement<HTMLElement>(root, "[data-config-list]");
  const configRefresh = queryElement<HTMLButtonElement>(
    root,
    "[data-config-refresh]",
  );
  let configs: ConfigFile[] = [];
  let configLoading = false;

  function configModifiedLabel(seconds: number): string {
    const label = formatTimestamp(seconds * 1000);
    return label ? `Modified ${label}` : "";
  }

  function configRow(item: ConfigFile, index: number): string {
    const meta = [formatSize(item.size), configModifiedLabel(item.modified)]
      .filter(Boolean)
      .join(" \u00b7 ");
    const badge = item.live
      ? `<span class="chip chip-success" title="Re-read while the app is running">Live</span>`
      : `<span class="chip chip-warn" title="Applies after OpenSail restarts">Restart</span>`;
    const action = isAdmin
      ? `<button class="btn-secondary btn-xs" data-config-edit="${index}">${icon("pencil", "h-3.5 w-3.5")} Edit</button>`
      : `<button class="btn-secondary btn-xs" data-config-view="${index}">${icon("info", "h-3.5 w-3.5")} View</button>`;
    return `
      <div class="card-soft flex flex-col gap-2 p-3 sm:flex-row sm:items-center">
        <div class="min-w-0 flex-1">
          <div class="flex flex-wrap items-center gap-2">
            <p class="truncate text-sm font-medium text-slate-200">${escapeHtml(item.label)}</p>
            ${badge}
          </div>
          <p class="truncate font-mono text-[11px] text-slate-500">${escapeHtml(item.name)}</p>
          <p class="mt-1 text-[11px] text-slate-500">${escapeHtml(meta)}</p>
        </div>
        ${action}
      </div>
    `;
  }

  function renderConfigs(): void {
    if (!configs.length) {
      configList.innerHTML = `<p class="rounded-xl border border-subtle bg-raised p-3 text-xs leading-5 text-slate-500">No configuration files were found in <span class="font-mono">configs/</span>.</p>`;
      return;
    }
    configList.innerHTML = configs.map(configRow).join("");
    configList
      .querySelectorAll<HTMLButtonElement>("[data-config-edit]")
      .forEach((button) => {
        button.addEventListener("click", () => {
          const item = configs[Number(button.dataset.configEdit)];
          if (item) void openConfig(item, true);
        });
      });
    configList
      .querySelectorAll<HTMLButtonElement>("[data-config-view]")
      .forEach((button) => {
        button.addEventListener("click", () => {
          const item = configs[Number(button.dataset.configView)];
          if (item) void openConfig(item, false);
        });
      });
  }

  async function loadConfigs(): Promise<void> {
    if (configLoading) return;
    configLoading = true;
    configRefresh.disabled = true;
    configRefresh.innerHTML = `${icon("refresh", "h-3.5 w-3.5")} Loading`;
    try {
      const data = await api<ConfigListResponse>("/api/configs");
      configs = data?.configs || [];
      renderConfigs();
    } catch (error) {
      configList.innerHTML = `<p class="rounded-xl border border-rose-400/20 bg-rose-400/10 p-3 text-xs leading-5 text-rose-200">${escapeHtml(errorText(error))}</p>`;
    } finally {
      configLoading = false;
      configRefresh.disabled = false;
      configRefresh.innerHTML = `${icon("refresh", "h-3.5 w-3.5")} Refresh`;
    }
  }

  async function openConfig(item: ConfigFile, editable: boolean): Promise<void> {
    let data: ConfigJsonResponse;
    try {
      data = await api<ConfigJsonResponse>(
        `/api/configs/${encodeURIComponent(item.name)}/json`,
      );
    } catch (error) {
      toast(errorText(error), "error");
      return;
    }

    const modal = openJsonEditor({
      title: editable ? "Edit configuration" : "View configuration",
      subtitle: item.name,
      text: data.text,
      size: data.size,
      modified: data.modified * 1000,
      editable,
      hint: `Most configuration files are read at start-up, so restart OpenSail to apply a change. Sampler and scheduler lists refresh automatically. Saving rewrites the file with two-space indentation.`,
      onSave: async (text) => {
        const result = await api<{ status?: string; config?: ConfigFile }>(
          `/api/configs/${encodeURIComponent(item.name)}/json`,
          {
            method: "PUT",
            body: { text, modified: data.modified },
          },
        );
        toast(result?.status || "Configuration saved.", "success");
        modal.close();
        await loadConfigs();
      },
    });
  }

  configRefresh.addEventListener("click", () => void loadConfigs());

  const restartButton = root.querySelector<HTMLButtonElement>("[data-restart]");

  async function waitForRestart(button: HTMLButtonElement): Promise<void> {
    const started = Date.now();
    let sawDown = false;
    while (Date.now() - started < 90_000) {
      await new Promise((resolve) => window.setTimeout(resolve, 750));
      try {
        const response = await fetch("/api/status", { cache: "no-store" });
        if (!response.ok) continue;
        // Wait until the old server has actually gone away, otherwise the
        // first poll can reload the page before the restart begins.
        if (sawDown || Date.now() - started > 4_000) {
          window.location.reload();
          return;
        }
      } catch {
        sawDown = true;
      }
    }
    toast(
      "OpenSail did not come back online. Check its console for errors.",
      "error",
    );
    setButtonBusy(button, false);
  }

  restartButton?.addEventListener("click", () => {
    if (!restartButton) return;
    void (async () => {
      const okay = await confirmDialog(
        "Restart OpenSail? Changes to the files in configs/ are applied on restart. Active generations must be finished first, and open chat and speech streams will close.",
        { title: "Restart OpenSail?", confirmLabel: "Restart" },
      );
      if (!okay) return;

      setButtonBusy(restartButton, true, "Restarting…");
      try {
        const result = await api<{ status?: string }>("/api/system/restart", {
          method: "POST",
        });
        toast(result?.status || "Restarting OpenSail…", "success");
      } catch (error) {
        toast(errorText(error), "error");
        setButtonBusy(restartButton, false);
        return;
      }
      await waitForRestart(restartButton);
    })();
  });

  const unloadButton = root.querySelector<HTMLElement>("[data-unload-models]");
  unloadButton?.addEventListener("click", () => {
    void postAction(unloadButton, "/free", {
      busyLabel: "Unloading…",
      successMessage: "Models unloaded.",
      body: { unload_models: true, free_memory: false },
    });
  });

  const freeButton = root.querySelector<HTMLElement>("[data-free-memory]");
  freeButton?.addEventListener("click", () => {
    void postAction(freeButton, "/free", {
      busyLabel: "Freeing…",
      successMessage: "Memory freed.",
      body: { unload_models: false, free_memory: true },
    });
  });

  const clearButton = root.querySelector<HTMLElement>("[data-clear]");
  clearButton?.addEventListener("click", () => {
    void postAction(clearButton, "/history", {
      busyLabel: "Clearing…",
      successMessage: "History cleared.",
      confirm: {
        message:
          "This removes every entry from ComfyUI's generation history. Generated files on disk are not deleted.",
        options: {
          title: "Clear history?",
          confirmLabel: "Clear History",
          danger: true,
        },
      },
    });
  });

  const clearMediaButton = root.querySelector<HTMLElement>("[data-clear-media]");
  clearMediaButton?.addEventListener("click", () => {
    void postAction(clearMediaButton, "/api/comfy/media/clear", {
      busyLabel: "Deleting…",
      successMessage: "ComfyUI media deleted.",
      confirm: {
        message:
          "This permanently deletes every file in ComfyUI's output, input and temp folders, including generated media and uploaded inputs. The media/ folder and saved workflows are not touched.",
        options: {
          title: "Clear ComfyUI generations?",
          confirmLabel: "Clear Generations",
          danger: true,
        },
      },
    });
  });

  await loadConfigs();
  return () => {};
}
