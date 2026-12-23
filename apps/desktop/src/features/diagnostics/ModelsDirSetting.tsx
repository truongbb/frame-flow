import { useEffect, useState } from "react";
import { open } from "@tauri-apps/plugin-dialog";
import { ConfirmDialog } from "@/components/app/ConfirmDialog";
import { Icons } from "@/components/app/icons";
import { Section } from "@/components/app/Section";
import { Button } from "@/components/ui/button";
import { useT } from "@/i18n";
import { getModelsDir, setModelsDir, type ModelsDirState } from "@/lib/desktop";
export function ModelsDirSetting() {
  const t = useT();
  const [current, setCurrent] = useState<ModelsDirState | null>(null);
  const [pending, setPending] = useState<{ path: string | null } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    void getModelsDir()
      .then((v) => {
        if (live) setCurrent(v);
      })
      .catch((e) => {
        if (live) setError(String(e));
      });
    return () => {
      live = false;
    };
  }, []);
  const choose = async () => {
    const p = await open({
      directory: true,
      multiple: false,
      title: t("diagnostics.modelsDir.pickerTitle"),
    });
    if (typeof p === "string") setPending({ path: p });
  };
  const confirm = async () => {
    if (!pending) return;
    setBusy(true);
    try {
      await setModelsDir(pending.path);
      setCurrent(await getModelsDir());
      setError(null);
    } catch (e) {
      setError(String(e));
    } finally {
      // Close on failure too: the error shows in the section, which the modal would cover.
      setPending(null);
      setBusy(false);
    }
  };
  return (
    <Section icon={Icons.folder} title={t("diagnostics.modelsDir.title")}>
      <p className="font-mono text-sm break-all text-text">
        {current
          ? t(current.is_default ? "diagnostics.modelsDir.currentDefault" : "diagnostics.modelsDir.current", { path: current.path })
          : t("diagnostics.modelsDir.loading")}
      </p>
      <div className="flex flex-wrap gap-2">
        <Button type="button" variant="outline" disabled={busy} onClick={() => void choose()}>
          <Icons.folder aria-hidden="true" />
          {t("diagnostics.modelsDir.choose")}
        </Button>
        <Button type="button" variant="outline" disabled={busy} onClick={() => setPending({ path: null })}>
          {t("diagnostics.modelsDir.useDefault")}
        </Button>
      </div>
      {error && <p role="alert" className="text-sm break-words text-danger">{error}</p>}
      <ConfirmDialog
        open={pending !== null}
        title={t("diagnostics.modelsDir.confirmTitle")}
        message={t("diagnostics.modelsDir.confirmMessage")}
        confirmLabel={t("diagnostics.modelsDir.confirm")}
        destructive={false}
        pending={busy}
        onConfirm={() => void confirm()}
        onCancel={() => setPending(null)}
      />
    </Section>
  );
}
